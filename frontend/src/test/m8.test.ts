import { describe, expect, it } from "vitest";
import { FAQ, pageHelp } from "../lib/help";
import { usesPeriod } from "../lib/period";

const q = (s = "") => new URLSearchParams(s);

describe("the period picker shows only where numbers depend on it", () => {
  it.each([
    ["/app", "", true],
    ["/app/designs/12", "", true],
    ["/app/sales", "", true],
    ["/app/sales", "tab=explore", true],
    ["/app/parties", "tab=dealers", true],
    ["/app/insights", "", true],
    ["/app/reports", "", true],
    ["/app/reports", "tab=profit", true],
    ["/app/reports", "tab=compare", false],
    ["/app/reports", "tab=dead", false],
    ["/app/stock", "", false],
    ["/app/stock", "tab=history", true],
    ["/app/purchase-plans", "", false],
    ["/app/purchase-plans", "tab=history", true],
    ["/app/sales/new", "", false],
    ["/app/settings", "", false],
    ["/app/inventory", "", false],
  ])("%s?%s -> %s", (path, search, expected) => {
    expect(usesPeriod(path, q(search))).toBe(expected);
  });
});

describe("help", () => {
  it("has tips for every main page", () => {
    for (const p of ["/app", "/app/inventory", "/app/designs/3", "/app/stock", "/app/sales", "/app/parties", "/app/purchase-plans",
      "/app/insights", "/app/reports", "/app/settings"]) {
      expect(pageHelp(p)?.tips.length, p).toBeGreaterThan(0);
    }
    expect(pageHelp("/app/platform")).toBeNull();
  });
  it("answers the common questions", () => {
    expect(FAQ.map((f) => f.q)).toContain("How do I change the period?");
    expect(FAQ.every((f) => f.a.length > 20)).toBe(true);
  });
});
