# Operator interface

A single-page app for the operator: Vite, React 19, TypeScript, Tailwind CSS v4, components from BoardUI (https://www.boardui.com).
The text in the interface is Russian.

- **Build:** `make ui` (Node 24) writes `web/dist`. Then `make run` serves the page at `http://localhost:8000/`. `docker compose up` builds it in a Node stage.
- **Development:** `make run` in one terminal, `cd web && npm install && npm run dev` in another. Open `http://localhost:5173/`.

| File | Screen |
|---|---|
| `src/Queue.tsx` | The queue: counters and a table of the appeals |
| `src/Appeal.tsx` | One appeal: the masked text, the card, the draft with its sources, the dialogue and the confirmation card |
| `src/Trace.tsx` | The tab «Трассировка»: each step of the agent with tokens and cost |
| `src/api.ts` | The requests to the service |
