# Castle chess

A local multiplayer chess site with SQLite accounts, legal moves, match pairing, game history, and Elo ratings. It listens on `127.0.0.1:3008` by default.

## Run

```bash
cd chess
npm ci
node server.mjs
```

Open `http://127.0.0.1:3008`. Create two accounts in separate browsers to play. Accounts begin at 1200 Elo; completed games use K=32 expected-score updates. Resignation and checkmate award wins; draws award draws.

Data is stored in `chess/data/chess.sqlite` (plus SQLite WAL files). Back up this directory to preserve accounts and games. Sessions last 30 days; passwords are salted and scrypt hashed. The installed service sets `CHESS_SECURE_COOKIE=1` for the HTTPS tunnel. The public route is `https://chess.shantry.com` → `http://127.0.0.1:3008`.

To install the user service: copy `chess.service` to `~/.config/systemd/user/`, run `systemctl --user daemon-reload`, then `systemctl --user enable --now chess.service`. A public hostname requires a separate reverse proxy or tunnel route to port 3008.

## Public policies

The account and game screens link to the [Castle Chess privacy notice](https://shantry.com/privacy/index.html#castle-chess) and [terms](https://shantry.com/terms/index.html#castle-chess).
