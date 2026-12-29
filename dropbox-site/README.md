# Drop Zone

Account-based upload gallery for this server. Sign up with an email address and password. Each account has 6 GiB of storage, including unfinished uploads. Email verification can be enabled for new registrations once the Resend sending domain and template are ready. Existing accounts can continue to sign in. Anyone with a unique file URL can download that file. Files and metadata stay in `data/`. Each account has an opaque ID and its own `data/accounts/<account-id>/files/`, `parts/`, and `previews/` directories. Metadata remains in `data/files.sqlite3`. On the server, `data` is a symlink to `/srv2/MediaArchive/DropZone` on the 2 TB drive mounted at `/srv2`. The former `/srv/MediaArchive/DropZone` path is also a compatibility symlink. Preserve the mount and symlinks when operating the service. The `DROP_DATA_DIR` environment variable can override this location. Back up the target directory and its contents together.

Drop Zone serves the shared title-on-black arrival assets for Shantry’s public apps under `/static/shantry-transition/`. The application entry at `/app` handles the homepage handoff, including the redirect from `/`. See the [shared arrival animation guide](../README.md#shared-shantry-arrival-animation).

## Start locally

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
DROP_SECRET="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" .venv/bin/gunicorn -b 127.0.0.1:3005 app:app
```

Open `http://127.0.0.1:3005/app` for local development. The included service binds to localhost and is reached from elsewhere through the existing Cloudflare Tunnel at `https://drop.shantry.com/app`. Store persistent `DROP_SECRET` in a private `.env` and install `drop-zone.service` under `~/.config/systemd/user/`. `DROP_HTTPS=1` is set for the public service. The Cloudflare tunnel's published application route points `drop.shantry.com` to `http://127.0.0.1:3005`. Share links use the public HTTPS hostname.

## Email verification

Verify `shantry.com` in Resend and publish a template with alias `drop-account-verification` and a string variable `CODE`. Its email should contain the six-digit code and explain that it expires after 15 minutes. Set `RESEND_API_KEY` to a domain-restricted sending key and `DROP_VERIFY_EMAIL=1` in the private `.env` before restarting the service. `DROP_MAIL_FROM` defaults to `Drop <mailbot@shantry.com>`. `DROP_VERIFY_TEMPLATE` can override the template alias. After submitting signup credentials, a separate verification screen displays the destination email address and accepts the six-digit code. Go back cancels the pending registration so the visitor can correct their credentials. A new account is created only after entering the correct code in the original browser session. Codes expire after 15 minutes and permit five incorrect attempts. Resend code sends a fresh six-digit code, invalidates the previous code on successful sending, and renews the 15-minute expiry. Resending is limited to once per minute and preserves the incorrect-attempt count. If sending is unavailable, registration can be retried.

The browser uploads in 8 MB pieces, with progress shown on the page. Files can be up to 2 GB each. The older plain form upload remains as a fallback for small files, with a 512 MB request limit; Cloudflare may impose a lower single-request limit. Deleting a file also invalidates its link. Back up `data/` to preserve uploads and links. Incomplete uploads are removed after 24 hours of inactivity or when cancelled.

Files can be organized into nested folders. Uploads go into the folder currently open. Use **Rename / move** beside a file or folder to change its name or destination. File share links keep working after rename or move. A folder must be empty before it can be deleted. Existing files and folders migrated into the legacy owner account. New accounts start with an empty library.

The server-local disc burner library keeps compatible links under `data/library/` for the original owner account. These paths are maintained internally.

Legacy owner images, audio, video, and PDFs can still be served directly at `https://drop.shantry.com/<filename>`; files in folders also work at `/<folder>/<filename>`. New accounts use unique tokenized preview links. For the owner account, **Copy direct link** copies the shortest available filename URL, including files inside folders when the filename is unique. **Copy media link** shares a URL for embedding in apps such as Discord. A filename that is unique across the library can be used at the root URL even when its file sits in a folder. Duplicate names need the folder path or the unique `/preview/<file-token>` URL. Other file types redirect to a download. **Copy download link** uses `/f/<file-token>`, which always downloads and survives renames and moves. Filename media URLs change when a file or folder is renamed or moved. Since filenames are guessable, treat these media URLs as public; use a random token URL when you need an unguessable URL.

Large GIFs get a smaller GIF for media links so they can fit in chat previews; download links always return the original. GIF conversion needs `ffmpeg`. The first view of an older large GIF may take a few seconds while its smaller copy is made.

The homepage and login response send `Cache-Control: private, no-store`. If Cloudflare previously cached the root URL before these headers were added, purge `https://drop.shantry.com/` from Cloudflare's cache once; the root path then redirects to `/app`.

## Public policies

The account and upload pages link to the [Drop Zone privacy notice](https://shantry.com/privacy/index.html#drop-zone), [terms](https://shantry.com/terms/index.html#drop-zone), and [file reporting instructions](https://shantry.com/terms/index.html#report-content). Keep the disclosures current when changing upload visibility or retention.
