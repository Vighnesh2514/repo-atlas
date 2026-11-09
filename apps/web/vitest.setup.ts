import "@testing-library/jest-dom/vitest";

import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

// Testing Library's automatic cleanup relies on global hooks, which are off.
afterEach(() => {
  cleanup();
});
