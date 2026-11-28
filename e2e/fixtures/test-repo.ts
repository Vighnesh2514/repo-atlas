import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";

import { e2eEnv } from "./env";

export interface TestRepoOptions {
  mutate?: boolean;
  name?: string;
  /** Adds a distinguishable comment and marker file without changing default fixtures. */
  variant?: string;
  /** Appends a review-scenario marker to the mutated helper source. */
  aiScenario?: string;
  /** Create (or skip) the Git repository. Defaults to true. */
  git?: boolean;
  /** Create an empty repository with no files. Defaults to false. */
  empty?: boolean;
  /** Add an unstaged binary modification. Defaults to false. */
  binaryChange?: boolean;
  /** Rename the TypeScript utility and update its importer. Defaults to false. */
  rename?: boolean;
  /** Keep or remove Python/TypeScript imports. Defaults to true. */
  resolvedImports?: boolean;
}

export interface TestRepo {
  path: string;
  name: string;
  markers: {
    source: string;
    symbol: string;
    unstaged: string;
    staged: string;
    untracked: string;
    unsupported: string;
    binary: string;
    secret: string;
    variant: string | null;
    aiScenario: string | null;
  };
}

const EMPTY_GIT_CONFIG = path.join(e2eEnv.root, "empty-gitconfig");
writeFileSync(EMPTY_GIT_CONFIG, "", { flag: "a" });

/**
 * Build a Git environment that cannot be redirected by the caller's shell.
 *
 * Every inherited `GIT_*` variable is removed case-insensitively, then the
 * controlled configuration is applied. This mirrors the backend's GitRunner
 * and protects the fixture from GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/etc.
 * pointing at a real repository.
 */
export function sanitizeGitEnvironment(
  source: NodeJS.ProcessEnv = process.env,
): NodeJS.ProcessEnv {
  const sanitized: NodeJS.ProcessEnv = {};
  for (const [key, value] of Object.entries(source)) {
    if (!key.toUpperCase().startsWith("GIT_")) {
      sanitized[key] = value;
    }
  }
  return {
    ...sanitized,
    GIT_CONFIG_NOSYSTEM: "1",
    GIT_CONFIG_SYSTEM: EMPTY_GIT_CONFIG,
    GIT_CONFIG_GLOBAL: EMPTY_GIT_CONFIG,
    GIT_ATTR_NOSYSTEM: "1",
    GIT_TERMINAL_PROMPT: "0",
    GIT_ASKPASS: "",
    GIT_PAGER: "cat",
  };
}

const IDENTITY = [
  "-c",
  "user.name=RepoAtlas E2E",
  "-c",
  "user.email=e2e@example.invalid",
  "-c",
  "commit.gpgsign=false",
  "-c",
  "core.autocrlf=false",
  "-c",
  "core.symlinks=false",
];

function git(cwd: string, args: string[], extraEnv: NodeJS.ProcessEnv = {}): string {
  return execFileSync("git", [...IDENTITY, ...args], {
    cwd,
    env: { ...sanitizeGitEnvironment(), ...extraEnv },
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
}

function writeFile(root: string, relative: string, content: string | Buffer): void {
  const target = path.join(root, relative);
  mkdirSync(path.dirname(target), { recursive: true });
  writeFileSync(target, content);
}

function safeVariant(value: string): string {
  return value.replace(/[^A-Za-z0-9._-]+/g, "-").replace(/^-+|-+$/g, "") || "variant";
}

export function createTestRepo(options: TestRepoOptions = {}): TestRepo {
  const mutate = options.mutate ?? true;
  const name = options.name ?? `repoatlas-fixture-${randomUUID().slice(0, 8)}`;
  const root = path.join(e2eEnv.reposDir, name);
  mkdirSync(root, { recursive: true });

  const variant = options.variant?.trim() || null;
  const aiScenario = options.aiScenario?.trim() || null;
  const gitEnabled = options.git ?? true;
  const empty = options.empty ?? false;
  const binaryChange = options.binaryChange ?? false;
  const rename = options.rename ?? false;
  const resolvedImports = options.resolvedImports ?? true;

  const markers: TestRepo["markers"] = {
    source: "def add(",
    symbol: "subtract",
    unstaged: "left * right",
    staged: "staged-change-marker",
    untracked: "untracked-change-marker",
    unsupported: "not parsed into symbols",
    binary: "assets/logo.png",
    secret: "src/leaked_value.py",
    variant,
    aiScenario,
  };

  if (empty) {
    if (gitEnabled) {
      git(root, ["init", "-b", "main"]);
    }
    return { path: root, name, markers };
  }

  const variantPrefix = variant ? [`# fixture-variant: ${safeVariant(variant)}`, ""] : [];
  const helpersBase = [
    ...variantPrefix,
    "def add(left: int, right: int) -> int:",
    "    return left + right",
    "",
    "",
    "def subtract(left: int, right: int) -> int:",
    "    return left - right",
    "",
  ];
  const helpersChanged = [
    ...variantPrefix,
    "def add(left: int, right: int) -> int:",
    "    return left + right",
    "",
    "",
    "def subtract(left: int, right: int) -> int:",
    "    return left - right",
    "",
    "",
    "def multiply(left: int, right: int) -> int:",
    "    return left * right",
    "",
    ...(aiScenario ? [`# e2e:${aiScenario}`, ""] : []),
  ];

  writeFile(root, "README.md", "# RepoAtlas E2E fixture\n\nDeterministic browser-test repository.\n");
  writeFile(root, "src/__init__.py", '"""Fixture package."""\n');
  writeFile(root, "src/helpers.py", helpersBase.join("\n"));
  writeFile(
    root,
    "src/core.py",
    resolvedImports
      ? ["from .helpers import add", "", "", "class Service:", "    def run(self, value: int) -> int:", "        return add(value, 1)", ""].join("\n")
      : ["class Service:", "    def run(self, value: int) -> int:", "        return add(value, 1)", ""].join("\n"),
  );
  writeFile(
    root,
    "src/app.ts",
    resolvedImports
      ? ['import { formatName } from "./lib/util";', "", "export function greet(name: string): string {", "  return `Hello, ${formatName(name)}`;", "}", ""].join("\n")
      : ["export function greet(name: string): string {", "  return `Hello, ${name}`;", "}", ""].join("\n"),
  );
  writeFile(
    root,
    "src/lib/util.ts",
    ["export function formatName(name: string): string {", "  return name.trim();", "}", ""].join("\n"),
  );
  writeFile(
    root,
    "src/view.tsx",
    resolvedImports
      ? ['import { greet } from "./app";', "", "export function View({ name }: { name: string }) {", "  return <p>{greet(name)}</p>;", "}", ""].join("\n")
      : ["export function View({ name }: { name: string }) {", "  return <p>{name}</p>;", "}", ""].join("\n"),
  );
  writeFile(
    root,
    "tests/test_helpers.py",
    ["from src.helpers import add", "", "", "def test_add() -> None:", "    assert add(1, 2) == 3", ""].join("\n"),
  );
  writeFile(root, "notes.txt", "Plain text notes. This file is not parsed into symbols.\n");
  writeFile(
    root,
    "assets/logo.png",
    Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d]),
  );
  writeFile(root, ".env", "REPO_ATLAS_E2E_SECRET=not-a-real-secret\n");
  writeFile(
    root,
    "id_rsa",
    "-----BEGIN OPENSSH PRIVATE KEY-----\nnot-a-real-private-key\n-----END OPENSSH PRIVATE KEY-----\n",
  );
  writeFile(
    root,
    "src/leaked_value.py",
    'API_TOKEN = "sk-abcdefghijklmnopqrstuvwxyz123456"\n',
  );
  if (variant) {
    const marker = safeVariant(variant);
    writeFile(
      root,
      "src/variant_marker.py",
      `VARIANT_MARKER = ${JSON.stringify(marker)}\n`,
    );
  }

  if (gitEnabled) {
    git(root, ["init", "-b", "main"]);
    git(root, ["add", "--all"]);
    git(root, ["commit", "-m", "seed fixture"], {
      GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
      GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
    });
  }

  if (mutate) {
    writeFile(root, "src/helpers.py", helpersChanged.join("\n"));
    writeFile(root, "src/staged_change.py", 'STAGED_MARKER = "staged-change-marker"\n');
    if (gitEnabled) {
      git(root, ["add", "src/staged_change.py"]);
    }
    writeFile(
      root,
      "src/untracked_change.py",
      'UNTRACKED_MARKER = "untracked-change-marker"\n',
    );
  }

  if (binaryChange) {
    writeFile(
      root,
      "assets/logo.png",
      Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0xff, 0xfe, 0xfd]),
    );
  }

  if (rename) {
    if (gitEnabled) {
      git(root, ["mv", "src/lib/util.ts", "src/lib/renamed-util.ts"]);
    } else {
      // Without Git there is nothing to stage; move the file directly.
      rmSync(path.join(root, "src/lib/util.ts"), { force: true });
      writeFile(
        root,
        "src/lib/renamed-util.ts",
        ["export function formatName(name: string): string {", "  return name.trim();", "}", ""].join("\n"),
      );
    }
    if (resolvedImports) {
      writeFile(
        root,
        "src/app.ts",
        ['import { formatName } from "./lib/renamed-util";', "", "export function greet(name: string): string {", "  return `Hello, ${formatName(name)}`;", "}", ""].join("\n"),
      );
    }
  }

  return { path: root, name, markers };
}
