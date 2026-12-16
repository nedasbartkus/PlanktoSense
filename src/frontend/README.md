# frontend

Parts of the PlanktoScope GUI.

### Container

Built by `src/docker/node.Dockerfile` (`frontend` target) and published by `src/compose.yaml` on host port 3000. The Nginx config in `src/docker/frontend.nginx.conf` falls back to `index.html` for client-side routes. `package-lock.json` is committed so the image can use `npm ci`.

The preview pages (`/preview` and the `/preview/node-red` iframe used by the Node-RED dashboard) now render the full-page `PlanktocamViewer.jsx` UI. It talks only to the host backend through the reverse proxy (`/stream.mjpg`, `/save-frame`, `/api/cam/*`, `/api/record/*`, `/api/motor/*`), so it works in mock mode without a camera or motor. Because the gitignored `reader.js` from upstream's MediaMTX setup is absent in a clean checkout, the image still creates a build-time stub for the older `Stream.jsx`, which is no longer used by those pages.

### Development

Install all dependencies including development tooling:

```sh
cd frontend
just setup-dev
```

Start service for development:

```sh
just dev
```

Use `http://planktoscope-sponge-bob:3000/bookmarks` for preview.

Run the code auto-formatter on the project:

```sh
just format
```

Run all checks (including code formatting and linting):

```sh
just test
```
