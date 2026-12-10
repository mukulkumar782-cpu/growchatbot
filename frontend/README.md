# Frontend — Groww MF FAQ

React 19 + TypeScript + Vite + Tailwind CSS.

## Run

```powershell
npm install
npm run dev
```

Dev server: <http://localhost:5173>. `/api/*` is proxied to the backend at
`http://127.0.0.1:8000`, so start the backend first:

```powershell
cd ../backend
..\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --port 8000
```

## Features

- Chat layout with the composer pinned to the bottom and the message list
  scrolling above it.
- Three example questions loaded from `GET /api/examples`.
- Answers stream over `POST /api/chat/stream` (SSE: `meta`, `delta`, `final`,
  `done`) with a JSON fallback.
- Citation card and collapsible pipeline trace rendered only from the
  structured response, never from answer prose.
- Persistent "Facts-only. No investment advice." disclaimer.
- Responsive at 390 px and 1440 px.

## Build

```powershell
npm run lint
npm run build
```
