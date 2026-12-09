# Aurora web

The dashboard at <https://aakashmanandhar.tech/aurora/>: React 19, TypeScript, Vite and Tailwind CSS 4.

```bash
npm ci
AURORA_API_TARGET=http://localhost:8010 npm run dev   # http://localhost:5174/aurora/
npm run lint
npm run build
```

The dev server forwards `/aurora/api` to the API, as nginx does in production. See the repository README for the full setup.
