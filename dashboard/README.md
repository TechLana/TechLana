# VinTab dashboard

Static HTML/CSS/JS with no build step. Adapted from the MAPOS wireframes.

- `index.html`: landing page
- `app.html` + `app.js`: live dashboard (mandate, start a watch, drop demo listings, live stepper, blocked/purchase cards, recent runs with Solana explorer links)

## Run it

- **Easiest:** the orchestrator serves it at http://localhost:8000/dashboard/ (same origin, nothing to configure).
- **Standalone:** `PORT=3000 ./start.sh`, then open http://localhost:3000/app.html. It talks to `http://localhost:8000`.
- **Hosted (Vercel):** `vercel --prod` from this folder. The orchestrator must be reachable publicly (e.g. a tunnel). Open `https://<deploy>/app.html?api=https://<tunnel-url>`. The URL is remembered and can be changed under Settings.

Orchestrator endpoints used: `GET /status`, `GET /runs`, `GET /watches`, `POST /watch`, `POST /watches/{id}/stop`, `POST /run`, `POST /market/drop`, and the SSE streams `/runs/{id}/events` and `/watches/{id}/events`.

Listing content is attacker-controlled. The dashboard only ever renders it with `textContent`.
