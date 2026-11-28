import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

import { test, expect } from "../fixtures/test";
import { e2eEnv } from "../fixtures/env";
import { createTestRepo, sanitizeGitEnvironment } from "../fixtures/test-repo";

const IDENTITY = [
  "-c",
  "user.name=RepoAtlas Sentinel",
  "-c",
  "user.email=sentinel@example.invalid",
  "-c",
  "commit.gpgsign=false",
  "-c",
  "core.autocrlf=false",
  "-c",
  "core.symlinks=false",
];

function cleanGit(cwd: string, args: string[], extraEnv: NodeJS.ProcessEnv = {}): string {
  return execFileSync("git", [...IDENTITY, ...args], {
    cwd,
    env: { ...sanitizeGitEnvironment(), ...extraEnv },
    encoding: "utf8",
    stdio: ["ignore", "pipe", "pipe"],
  });
}

function removeTree(target: string): void {
  rmSync(target, { recursive: true, force: true, maxRetries: 20, retryDelay: 100 });
}

function normalizePath(value: string): string {
  return path.resolve(value).replace(/\//g, "\\").toLowerCase();
}

test("inherited GIT_* variables cannot redirect fixture Git commands", async () => {
  const sentinel = mkdtempSync(path.join(tmpdir(), "repoatlas-sentinel-"));
  const template = mkdtempSync(path.join(tmpdir(), "repoatlas-git-template-"));
  const fixtureName = `sanitizer-fixture-${randomUUID().slice(0, 8)}`;
  const relativeToRoot = path.relative(e2eEnv.root, sentinel);
  expect(relativeToRoot.startsWith("..") || path.isAbsolute(relativeToRoot)).toBe(true);

  writeFileSync(path.join(sentinel, "sentinel.txt"), "sentinel\n");
  mkdirSync(template, { recursive: true });
  writeFileSync(path.join(template, "INJECTED_TEMPLATE.txt"), "must not reach the fixture\n");

  cleanGit(sentinel, ["init", "-b", "main"]);
  cleanGit(sentinel, ["add", "sentinel.txt"]);
  cleanGit(sentinel, ["commit", "-m", "sentinel seed"], {
    GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
    GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
  });

  const headBefore = cleanGit(sentinel, ["rev-parse", "HEAD"]).trim();
  const indexBefore = cleanGit(sentinel, ["ls-files", "-s"]);
  const statusBefore = cleanGit(sentinel, ["status", "--porcelain=v1"]);

  const pollution: Record<string, string> = {
    GIT_DIR: path.join(sentinel, ".git"),
    GIT_WORK_TREE: sentinel,
    GIT_INDEX_FILE: path.join(sentinel, ".git", "index"),
    GIT_OBJECT_DIRECTORY: path.join(sentinel, ".git", "objects"),
    GIT_ALTERNATE_OBJECT_DIRECTORIES: path.join(sentinel, ".git", "objects"),
    GIT_CONFIG_COUNT: "1",
    GIT_CONFIG_KEY_0: "user.name",
    GIT_CONFIG_VALUE_0: "Injected Sentinel",
    GIT_TEMPLATE_DIR: template,
    git_dir: path.join(sentinel, ".git"),
  };
  const originalEnv = new Map<string, string | undefined>();
  for (const key of Object.keys(pollution)) {
    originalEnv.set(key, process.env[key]);
    process.env[key] = pollution[key];
  }

  try {
    const sanitized = sanitizeGitEnvironment({
      ...process.env,
      GIT_DIR: "C:\\should-be-removed",
      git_dir: "C:\\also-removed",
      GIT_WORK_TREE: "C:\\removed",
      GIT_INDEX_FILE: "C:\\removed-index",
      GIT_CONFIG_COUNT: "2",
      GIT_CONFIG_KEY_0: "x",
      GIT_CONFIG_VALUE_0: "y",
      GIT_TEMPLATE_DIR: "C:\\removed-template",
    });
    expect(sanitized.GIT_DIR).toBeUndefined();
    expect(sanitized.git_dir).toBeUndefined();
    expect(sanitized.GIT_WORK_TREE).toBeUndefined();
    expect(sanitized.GIT_INDEX_FILE).toBeUndefined();
    expect(sanitized.GIT_CONFIG_COUNT).toBeUndefined();
    expect(sanitized.GIT_CONFIG_KEY_0).toBeUndefined();
    expect(sanitized.GIT_TEMPLATE_DIR).toBeUndefined();
    expect(sanitized.GIT_CONFIG_NOSYSTEM).toBe("1");
    expect(sanitized.GIT_CONFIG_SYSTEM).toBe(path.join(e2eEnv.root, "empty-gitconfig"));
    expect(sanitized.GIT_CONFIG_GLOBAL).toBe(path.join(e2eEnv.root, "empty-gitconfig"));
    expect(sanitized.GIT_ATTR_NOSYSTEM).toBe("1");

    const fixture = createTestRepo({ name: fixtureName });
    expect(path.relative(e2eEnv.reposDir, fixture.path).startsWith("..")).toBe(false);
    expect(cleanGit(fixture.path, ["log", "-1", "--pretty=%s"]).trim()).toBe("seed fixture");
    expect(cleanGit(fixture.path, ["log", "-1", "--pretty=%an"]).trim()).toBe("RepoAtlas E2E");
    expect(normalizePath(cleanGit(fixture.path, ["rev-parse", "--show-toplevel"]).trim())).toBe(
      normalizePath(fixture.path),
    );
    expect(cleanGit(fixture.path, ["ls-files"]).includes("src/helpers.py")).toBe(true);
    expect(existsSync(path.join(fixture.path, ".git", "INJECTED_TEMPLATE.txt"))).toBe(false);

    expect(cleanGit(sentinel, ["rev-parse", "HEAD"]).trim()).toBe(headBefore);
    expect(cleanGit(sentinel, ["ls-files", "-s"])).toBe(indexBefore);
    expect(cleanGit(sentinel, ["status", "--porcelain=v1"])).toBe(statusBefore);
    expect(cleanGit(sentinel, ["ls-files"]).trim()).toBe("sentinel.txt");
    expect(cleanGit(sentinel, ["log", "--oneline"]).trim().split(/\r?\n/)).toHaveLength(1);
    expect(
      cleanGit(sentinel, ["ls-files"]).includes("src/helpers.py"),
    ).toBe(false);
  } finally {
    for (const [key, value] of originalEnv) {
      if (value === undefined) {
        delete process.env[key];
      } else {
        process.env[key] = value;
      }
    }
    removeTree(path.join(e2eEnv.reposDir, fixtureName));
    removeTree(template);
    removeTree(sentinel);
  }
});
