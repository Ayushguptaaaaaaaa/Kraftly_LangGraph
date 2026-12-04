/** Pages whose numbers depend on the period picked in the header (the picker only shows on these). */
export function usesPeriod(pathname: string, search: URLSearchParams): boolean {
  const tab = search.get("tab");
  if (pathname === "/app" || pathname === "/app/") return true;
  if (pathname.startsWith("/app/designs/")) return true;
  if (["/app/insights", "/app/parties", "/app/sales"].includes(pathname)) return true;
  if (pathname === "/app/stock") return (tab ?? "quick") !== "quick";
  if (pathname === "/app/purchase-plans") return tab === "history";
  if (pathname === "/app/reports") return tab !== "compare" && tab !== "dead";
  return false;
}
