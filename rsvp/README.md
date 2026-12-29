# RSVP

A small RSVP server styled with Simple.css. The home page has no admin link. Admins create invitations at `/admin`; each invitation gets a unique guest link. The admin page also links to an editor for each invitation's title, link, date, time zone, location, details, and images. Editing keeps existing acceptances. Guest acceptances are stored in SQLite and listed on the admin page; admins can remove individual acceptances there.

The public homepage accepts Shantry’s title-on-black arrival handoff using the shared static assets. Its content security policy permits those assets; guest invitations and the admin area retain their original policy. See the [shared arrival animation guide](../README.md#shared-shantry-arrival-animation).

## Run

```sh
python3 rsvp/app.py
```

Open `http://127.0.0.1:3007/admin` and sign in with username `admin`. On the first run, the app generates a password in `rsvp/data/admin_password` (mode 0600). You can instead set `RSVP_ADMIN_PASSWORD` in the environment. The database is `rsvp/data/rsvp.sqlite3`. Images are stored in `rsvp/data/images/`. Back up the entire `data` directory to retain invitations, images, and acceptances.

Create or edit an RSVP to upload up to five PNG, JPEG, GIF, or WebP images (5 MB each). On the edit page, check **Remove image** to delete an existing image; you can add replacement images in the same save.

Set an optional custom link when creating an invitation, or change it later in the editor. Links use letters, numbers, hyphens, or underscores and are unique across invitations. Changed links become the new share URL; previously shared links redirect to the new one. Guest pages include Open Graph and social-card metadata with the event title, date, location, and details. The first uploaded image is the preview image for shared links; for a good large preview, use a clear landscape image at least 900 pixels wide. Previews may be cached by messaging apps, so edits might not appear there immediately.

Dates entered in the date and time field display in a readable format on invitation and admin pages. After accepting a dated invitation, guests see a reminder and an **Add to calendar** link that downloads an `.ics` file containing the title, date, location, and details. Timed calendar entries default to a one-hour block; date-only entries are all day. The form's time zone determines the correct calendar time for guests in other regions, but the guest pages do not show it or the calendar duration. Existing invitations default to `America/New_York`; set `RSVP_DEFAULT_TIME_ZONE` to change the default for new invitations. The admin page keeps the create form and acceptance lists collapsed until opened.

## Free email reminders

Guests with a dated invitation can optionally check **Email me one reminder** when they enter an email address. Only newly opted-in acceptances receive email; existing addresses are not opted in. The reminder job checks every 15 minutes and sends once per event and email address, approximately 24 hours before the event. A guest who opts in less than 24 hours before the event receives the reminder on the next check. Date-only events use 9:00 AM in the event's time zone as their start time. Past events do not receive reminders. The admin page marks acceptances that requested a reminder.

The app uses standard SMTP and needs no Python packages. [Resend's free plan](https://resend.com/pricing) currently includes 3,000 emails per month, capped at 100 per day, and supports a verified `shantry.com` sender. Create a free Resend account, verify `shantry.com` with the DNS records Resend provides, and create an API key with sending permission. Set up the credential in the private file below (replace the example key):

```sh
install -m 600 /dev/null /home/aidensmith/obaffle/rsvp/data/mail.env
cat > /home/aidensmith/obaffle/rsvp/data/mail.env <<'EOF'
RSVP_SMTP_PASSWORD=re_your_api_key_here
EOF
chmod 600 /home/aidensmith/obaffle/rsvp/data/mail.env
```

To send RSVP confirmation emails from the same timer, set `RSVP_CONFIRM_EMAIL=1` in `mail.env` and reload/restart the RSVP service. The email field then explains that the optional address is used for confirmation. New responses with an email receive one confirmation per event and address on the next timer check. The existing reminder checkbox controls subsequent event reminders. To use Drop’s sender, set `RSVP_FROM_EMAIL=mailbot@shantry.com` and `RSVP_FROM_NAME=Drop` in `mail.env`.

The defaults are `RSVP_SMTP_HOST=smtp.resend.com`, `RSVP_SMTP_PORT=465`, `RSVP_SMTP_USER=resend`, `RSVP_FROM_EMAIL=jedediah@shantry.com`, and `RSVP_FROM_NAME=Jedediah`. Set any of those in `mail.env` to use another SMTP provider or sender. The private file is under `rsvp/data/`, which is kept out of Git. The service does not attempt delivery until `RSVP_SMTP_PASSWORD` is configured. `jedediah@shantry.com` can be a send-only address; set up an inbound route separately if you want guest replies.

Enable the scheduled job with:

```sh
ln -s /home/aidensmith/obaffle/rsvp/rsvp-reminders.service ~/.config/systemd/user/rsvp-reminders.service
ln -s /home/aidensmith/obaffle/rsvp/rsvp-reminders.timer ~/.config/systemd/user/rsvp-reminders.timer
systemctl --user daemon-reload
systemctl --user enable --now rsvp-reminders.timer
```

Run `python3 rsvp/reminders.py --dry-run` to count currently due reminders without sending, or `systemctl --user start rsvp-reminders.service` to trigger a real check after configuring SMTP. The timer retries unsent reminders on its next run while the event remains in the future. If the free provider's daily quota is exceeded, an error is logged and remaining reminders wait for the next check.

`RSVP_HOST` and `RSVP_PORT` set the listen address and port; the defaults are `127.0.0.1:3007`. If you expose the app outside your machine, put it behind HTTPS so the admin password is not sent over plain HTTP. The admin URL is deliberately absent from the public page, but its password is what protects it.

Set `RSVP_PUBLIC_URL` to the public base URL if you use a reverse proxy or tunnel. The admin page uses it when displaying guest links.

## Home server and Cloudflare Tunnel

The included `rsvp.service` starts the app on `127.0.0.1:3007` and sets `RSVP_PUBLIC_URL=https://rsvp.shantry.com`. Install it with:

```sh
ln -s /home/aidensmith/obaffle/rsvp/rsvp.service ~/.config/systemd/user/rsvp.service
systemctl --user daemon-reload
systemctl --user enable --now rsvp.service
```

In Cloudflare Zero Trust, add a **Published application** route to the existing remotely managed `obama-phone` tunnel: hostname `rsvp.shantry.com`, service type **HTTP**, service URL `http://127.0.0.1:3007`. No separate tunnel process or inbound firewall port is needed. The public page is `https://rsvp.shantry.com/`; the unlinked, password-protected admin page is `https://rsvp.shantry.com/admin`.

## Public policies

The RSVP homepage and invitation form link to the [guest privacy notice](https://shantry.com/privacy/index.html#rsvp). The invitation form tells guests that the organizer can see their name and optional email.
