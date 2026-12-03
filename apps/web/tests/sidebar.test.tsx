import { render, screen } from "@testing-library/react";
import type { AnchorHTMLAttributes, ReactNode } from "react";
import { describe, expect, it, vi } from "vitest";

import { Sidebar } from "@/components/layout/sidebar";

vi.mock("next/navigation", () => ({
  usePathname: () => "/architecture",
}));

vi.mock("next/link", () => ({
  default: ({
    href,
    children,
    ...props
  }: { href: string; children: ReactNode } & AnchorHTMLAttributes<HTMLAnchorElement>) => (
    <a href={href} {...props}>
      {children}
    </a>
  ),
}));

describe("Sidebar", () => {
  it("renders every navigation section", () => {
    render(<Sidebar />);

    for (const label of [
      "Dashboard",
      "Repositories",
      "Git Changes",
      "Code Explorer",
      "Architecture Map",
      "Impact Analysis",
      "AI Assistant",
      "Settings",
    ]) {
      expect(screen.getByRole("link", { name: label })).toBeInTheDocument();
    }
  });

  it("marks only the current section as active", () => {
    render(<Sidebar />);

    expect(screen.getByRole("link", { name: "Architecture Map" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Dashboard" })).not.toHaveAttribute("aria-current");
  });

  it("states the local-first guarantee", () => {
    render(<Sidebar />);

    expect(screen.getByText(/indexing and static analysis run locally/i)).toBeInTheDocument();
  });
});
