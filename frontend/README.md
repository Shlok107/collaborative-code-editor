# Syncraft frontend

The React client is part of the Syncraft repository. See the [root README](../README.md) for the full architecture and setup instructions.

From this directory:

```sh
npm install
npm start
npm test -- --watchAll=false
npm run build
```

The development server uses `http://localhost:8001` for the API and derives the WebSocket URL from it. To change these values, set `REACT_APP_API_URL` and `REACT_APP_WS_URL` before starting the dev server.
