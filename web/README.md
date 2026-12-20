# Operator interface

A single-page app for the operator: Vite, React 19, TypeScript, Tailwind CSS v4.
The components and the theme tokens are from BoardUI (https://www.boardui.com).
The text in the interface is Russian.

## Build

Node 24 and npm 11 are necessary.

```
make ui
```

This command installs the npm packages and writes `web/dist`.
Then `make run` serves the interface at `http://localhost:8000/`.
The API routes keep their paths. If `web/dist` is not there, the service gives only the API.

`docker compose up --build` builds the interface in a Node stage. Node is not necessary on your computer.

## Development

Start the service and the Vite server in two terminals:

```
make run
make ui-dev
```

Open `http://localhost:5173/`. Vite sends `/queue`, `/appeals`, `/sessions` and `/health` to `localhost:8000`.

## Screens

- `src/Queue.tsx`: the queue. Counters and a table of the appeals. A row opens the appeal.
- `src/Appeal.tsx`: one appeal. The masked text, the card, the draft and its sources, the dialogue with the agent and the confirmation card.
- `src/Trace.tsx`: the tab «Трассировка». Each step of the agent and the totals of the session.
- `src/App.tsx`: the header with the operator token and the switch between the two screens. The address `#A-001` opens the appeal `A-001`.
- `src/api.ts`: the requests to the service. `src/ui.tsx`: the Russian labels and small shared parts.

The operator token is in `localStorage` (key `operatorToken`, default `demo-token-1`).
Each request sends `Authorization: Bearer <token>`.
An API error shows as a notification with the message of the server.

## BoardUI components

The BoardUI CLI copies the component source into `src/components`, `src/styles`, `src/utils` and `src/hooks`.
This source is in the repository, thus the build does not call the CLI. Only free components are used.

| Component | Use |
|---|---|
| Stat Cards | counters of the queue, totals of the trace |
| Table | the queue |
| Chip | priority, confidence, status, kind of a step |
| Tabs | «Работа с обращением» and «Трассировка» |
| Button | all actions |
| Textarea | the message to the agent |
| Input | the operator token |
| Agent Thinking | the line «Агент работает» |
| Composer Loader | the glow of the message field while the agent works |
| Accordion | the steps of the trace |
| Toast | API errors |
| Skeleton | loading states |
| Divider | the heading of the sources |
| Direction Provider | locale `ru` |

Notification, Avatar, Close Button and Tooltip are parts of Toast and Stat Cards.

To add a component:

```
cd web
DO_NOT_TRACK=1 BOARDUI_TELEMETRY_DISABLED=1 npx boardui@latest add <name> --yes
```

The two variables stop the usage report of the CLI.
