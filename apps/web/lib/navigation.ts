import type { IconName } from "@/components/ui/icons";

export interface NavItem {
  label: string;
  href: string;
  icon: IconName;
}

export const workspaceNavigation: readonly NavItem[] = [
  { label: "Dashboard", href: "/", icon: "dashboard" },
  { label: "Repositories", href: "/repositories", icon: "repositories" },
  { label: "Git Changes", href: "/changes", icon: "branch" },
  { label: "Code Explorer", href: "/explorer", icon: "code" },
  { label: "Function Graph", href: "/functions", icon: "graph" },
  { label: "Test Impact", href: "/tests", icon: "branch" },
  { label: "Coverage Evidence", href: "/coverage", icon: "shield" },
  { label: "Architecture Map", href: "/architecture", icon: "graph" },
  { label: "Impact Analysis", href: "/impact", icon: "branch" },
  { label: "AI Assistant", href: "/assistant", icon: "sparkles" },
];

export const systemNavigation: readonly NavItem[] = [
  { label: "Settings", href: "/settings", icon: "settings" },
];

export const allNavigation: readonly NavItem[] = [
  ...workspaceNavigation,
  ...systemNavigation,
];

export function isActivePath(pathname: string, href: string): boolean {
  if (href === "/") {
    return pathname === "/";
  }
  return pathname === href || pathname.startsWith(`${href}/`);
}

export function getNavItem(pathname: string): NavItem | undefined {
  return allNavigation.find((item) => isActivePath(pathname, item.href));
}
