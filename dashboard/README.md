# VinTab dashboard

Apple-inspired, dependency-free browser dashboard for TechLana's RetroRack prototype. Uses the requested CSS variables, local SVG illustrations and native browser SSE. No npm installation, API keys or external assets.

## Run

Copy this `dashboard/` directory into the repository root. It includes an executable `start.sh` compatible with `run_demo.sh`.

```bash
cd dashboard
./start.sh
```

Open http://localhost:3000. For Windows without Bash, run `python -m http.server 3000` from the dashboard directory. Run the team's orchestrator/verification separately or via the root launcher. By default, the dashboard tries `http://<dashboard hostname>:8000`. Use the gear icon to connect to an explicitly configured orchestrator origin, e.g. `http://10.201.89.84:8000`. The browser must be able to reach that server; configure CORS appropriately. Feed URLs come from `/status` and are passed unchanged to the orchestrator. Keep the browser and backend on the controlled demo network.

Open `http://localhost:3000/?preview=1` for the clearly labelled offline preview. Preview never makes backend requests or blockchain transactions. It contains illustrative sample events, not measured results. Use connection settings to switch to live mode. The HTML can also be opened as a standalone file for offline preview (append `?preview=1`, or select preview from the gear dialog).

## Demo flow

On a fresh backend with 20 USDC budget and real verification configured:
1. Start watching, wait for the watcher ready event, drop the scam listing; inspect its actual evidence.
2. Stop watching; select **Test refund**. With no watcher, a drop explicitly starts a single manual `/run`. Wait for `refunded` and budget restoration.
3. Start a fresh watcher, drop the clean listing; wait for `released`. Expected remaining budget: 6 USDC. Do not restart the backend while escrow is pending.

Demo controls require explicit confirmation in live mode; they can initiate payments if a funded payment service is configured. Keep real-payment tests opt-in. Delivery is simulated. External payment configuration alone is not proof of on-chain execution. Explorer links are only presented for plausible non-mock signatures from a configured external service, and transaction status must be verified on the explorer. No fake transaction links are generated. No dashboard action attempts recovery or automatic financial retries. `recovery_required` is prominently displayed and demo drops disabled until a human reconciles it.

## API wiring

- `GET /health`, `GET /status` for service configuration, mandate and authoritative budget.
- `POST /watch`, `GET /watches/{id}/events`, `GET /watches/{id}`, `POST /watches/{id}/stop`.
- `POST /market/drop`, `POST /run`, `GET /runs/{id}/events`, `GET /runs/{id}`.
- Events deduplicated by stream ID and sequence; reconnect falls back to GET history. Terminal streams close. Session storage keeps observed IDs (not credentials or wallet secrets). Events are escaped before being rendered, including suspicious markup.
- `recovery_required` displays reconciliation warning, tab transaction evidence when provided, and disables further demo drops. Backend security/policy is authoritative, not this client.
- Dashboard shows read-only mandate; no unsupported mandate-edit endpoints invented. The backend's own `/status` is the source of financial truth. Counts refer only to runs observed in this browser session.

## Integration notes

Based on main `6f4def368be53ffaffd44188eefdd2f2fa54952f` and the documented SSE contract. Backend configuration is checked before initiating purchases. This is a demo dashboard, not a secure public multi-tenant application. Actual Solana escrow, wallet balances, live Claude inference and LAN deployment require the team's final integration rehearsal.

## Browser regression checks

```bash
python -m pip install playwright
python -m playwright install chromium
python test_ui.py
```

Use `CHROMIUM_PATH` if using an existing Chromium executable. The test injects a controlled API/SSE fixture, not a live backend. Verified preview navigation, responsive layout, presentation view, sample release/refund, watcher/manual dispatch, repeated event deduplication, literal rendering of hostile markup, recovery lockout and simulated transaction labels. The real LAN server and real escrow service still require integration testing.

For judging, toggle **Presentation view** to prioritise the mandate, findings and evidence without the decorative overview. **Reset preview** creates an empty 20 USDC example budget for offline rehearsal only; it never resets the live backend.
