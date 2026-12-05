// Where the VinTab orchestrator lives. Resolution order:
//   1. ?api=https://... in the URL (also remembered for next time)
//   2. a previously remembered value
//   3. the page's own origin, when the orchestrator itself serves the dashboard (/dashboard/)
//   4. DEFAULT_API below (edit this before deploying, e.g. to your tunnel URL)
const DEFAULT_API = "http://localhost:8000";

window.VINTAB_API = (() => {
  const fromQuery = new URLSearchParams(location.search).get("api");
  if (fromQuery) {
    localStorage.setItem("vintab_api", fromQuery.replace(/\/+$/, ""));
  }
  const remembered = localStorage.getItem("vintab_api");
  if (remembered) return remembered;
  if (location.pathname.startsWith("/dashboard")) return location.origin;
  return DEFAULT_API;
})();
