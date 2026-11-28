import { expect, request, test as base, type APIRequestContext } from "@playwright/test";

import { e2eEnv, isLoopbackHost } from "./env";
import { createTestRepo, type TestRepo } from "./test-repo";
import {
  deleteRepositorySafely,
  registerRepository,
  startScan,
  waitForScan,
  type Repository,
} from "../support/api";

export interface RepoFactory {
  fixture(options?: { mutate?: boolean; name?: string }): TestRepo;
  register(fixture: TestRepo, options?: { scan?: boolean }): Promise<Repository>;
  create(options?: {
    mutate?: boolean;
    name?: string;
    scan?: boolean;
  }): Promise<{ fixture: TestRepo; repository: Repository }>;
}

type WorkerFixtures = {
  api: APIRequestContext;
};

type TestFixtures = {
  repoFactory: RepoFactory;
  networkGuard: void;
};

export const test = base.extend<TestFixtures, WorkerFixtures>({
  api: [
    async ({}, use) => {
      const context = await request.newContext({ baseURL: e2eEnv.webUrl });
      await use(context);
      await context.dispose();
    },
    { scope: "worker" },
  ],

  repoFactory: async ({ api }, use) => {
    const created: number[] = [];

    const factory: RepoFactory = {
      fixture(options) {
        return createTestRepo(options);
      },
      async register(fixture, options = {}) {
        const repository = await registerRepository(api, fixture.path);
        created.push(repository.id);
        if (options.scan !== false) {
          await startScan(api, repository.id);
          const run = await waitForScan(api, repository.id);
          if (run.status !== "completed") {
            throw new Error(
              `Scan for ${repository.name} ended as ${run.status}: ${run.error_message ?? "no error message"}`,
            );
          }
        }
        return repository;
      },
      async create(options = {}) {
        const fixture = createTestRepo(options);
        const repository = await factory.register(fixture, { scan: options.scan });
        return { fixture, repository };
      },
    };

    await use(factory);

    for (const repositoryId of created.reverse()) {
      await deleteRepositorySafely(api, repositoryId);
    }
  },

  networkGuard: [
    async ({ context }, use) => {
      const violations: string[] = [];
      await context.route("**/*", async (route) => {
        const requestUrl = route.request().url();
        let parsed: URL;
        try {
          parsed = new URL(requestUrl);
        } catch {
          await route.continue();
          return;
        }

        if (
          ["http:", "https:", "ws:", "wss:"].includes(parsed.protocol) &&
          !isLoopbackHost(parsed.hostname)
        ) {
          violations.push(requestUrl);
          await route.abort("blockedbyclient");
          return;
        }
        await route.continue();
      });

      await use(undefined);
      expect(
        violations,
        `Browser requested non-loopback hosts: ${violations.join(", ")}`,
      ).toEqual([]);
    },
    { auto: true },
  ],
});

export { expect };
