# Contact List

A free address book that lives on **your own computer**. Store, search and organise the
people and companies in your life, without giving them to an online service. If you use
Google Contacts, it can also keep the two in step.

It is for one person on one computer. You open it in your web browser, but the pages come
from a small program on your machine, not from the internet. Start it and it sits quietly in
your system tray (the small icons near the clock). Click its icon and choose
**Open Contact List** when you want the page.

**To get it**, download one file for Linux, Windows or macOS: see [Get started](#get-started).

- 🔒 **Private by design** — nothing leaves your computer except the Google sync you choose
  to run and an address you choose to show on a map, and other computers cannot reach the app.
- 💻 **Nothing else to install** — each download is complete.
- 🪶 **Small and simple** — no account, no cloud, no adverts.

## Features

**Your contacts**
- **People and companies** — a name, free-form notes, and as many as 21 emails and 21 phone
  numbers, each with a label such as Mobile, Work or your own words. The first one is the main
  one, which the contact list shows.
- **Photos & avatars** — upload a photo, or let Google sync pull one in; a coloured
  initial is shown otherwise.
- **Custom fields** — add your own fields (birthday, address, anything) to any contact,
  no setup needed. An address has a link that shows it on OpenStreetMap; it is sent there only
  when you click.
- **Tags / labels** — group contacts with free-text labels like "family", "work", "gym",
  and filter the list to any combination of them.
- **Favourites** — star the people you contact most to pin them to the top.
- **Many at once** — tick several contacts to tag, star, export, merge or delete them together, or
  to copy their email addresses.
- **Trash** — a deleted contact waits 30 days on the Trash page, where you can put it back with
  its photo and tags. So does a contact you merged into another one.

**Finding and organising**
- **Fast search** — by name, any email or phone, notes, *and* custom-field values.
- **Filter, sort, paginate** — by contact type, first letter, or tag.
- **Duplicate detection & merge** — find likely duplicates and combine them, choosing
  which details to keep.
- **Upcoming birthdays** — a page listing whose birthday is coming up (and the age
  they'll turn). The tray icon can also remind you when the app starts; choose how
  many days ahead under Settings, Dates & Time. Download them all as a calendar file
  (.ics), or let a calendar app on the same computer subscribe to that button's address.

**Import / export**
- **Export what you see** — the export buttons on the contact list follow your search and
  filters. The Import page exports everyone.
- **CSV** — import with a column-matching screen that remembers your choices, and export
  the main fields (name, type, emails, phones, notes, tags and dates). Custom fields and the
  labels of emails and phones go out in vCard only.
- **vCard (.vcf)** — import and export standard vCard files. Birthdays, addresses and organizations use the standard fields other contact apps read, and custom fields, tags, and every email and phone with its label round-trip. Download one contact from its page. Phone exports in the older quoted-printable encoding import too.

**Google Contacts sync (optional)**
- **Two-way** — pull your Google contacts in, and push local edits and new contacts back;
  newest edit wins on conflicts. Deletions are never pushed. See the setup below.

**Make it yours**
- **Settings page** — timezone and date format, light/dark/colour themes, compact or roomy
  layout, list or card view, default phone region, contacts per page, and default sort — all
  remembered.

## Get started

### Option 1 — Download and run (easiest, no Python needed)

Grab the file for your operating system from the
[**Releases page**](https://github.com/milnet01/contact-list/releases) — each one is
completely self-contained, so there's nothing else to install.

| Your OS | Download | How to run it |
|---------|----------|---------------|
| **Linux** | `Contact-List-x86_64.AppImage` | Make it executable (`chmod +x`) and double-click, or run it from a terminal. |
| **Windows** | `Contact-List.exe` | Double-click. If SmartScreen warns about an unknown app, choose **More info → Run anyway**. |
| **macOS** (Apple Silicon — M1/M2/M3 or newer) | `Contact-List.dmg` | Open it, drag **Contact List** to Applications, then launch. The first time, **right-click → Open** to get past Gatekeeper. Intel Macs aren't supported by this build. |

Starting the app puts a small **system-tray icon** near your clock and otherwise stays
out of your way — **it does not open a browser tab by itself**. Click the icon for
**Open Contact List**, **Restart**, and **Quit**: a persistent control point that
doesn't depend on having a browser tab open. Launching the app a second time while
it's already running also just opens the page.

If the tray icon fails to start, the app opens your browser instead, so you're never left
with no way to reach it. Without the icon, use the **Server** tab of the **Settings** page
to restart the app or shut it down.

**The tray is not yet tested on GNOME.** GNOME has no tray unless you add the "AppIndicator
and KStatusNotifierItem Support" extension, and the app may not notice the tray is missing.
On GNOME, add that extension, or open `http://localhost:5002` yourself.

**To update**, quit the app, download the new file and put it in place of the old one. Your
contacts are kept in a separate folder, so they stay. An older version may not be able to
save to contacts a newer one has opened, so [make a backup](#your-data-and-backups) first.

### Option 2 — Run from source (for developers)

Requirements: **Python 3.12 or newer**. These steps are written for **Linux**; running from
source on Windows or macOS is not documented.

**Linux only — for the tray icon**, also install the system GTK/AppIndicator packages.
They can't come from `pip` (PyGObject has no binary wheel), so `run.sh` builds its
virtual environment with `--system-site-packages` to borrow the system's copies. Without
them everything still works; you just get no icon.

```bash
# openSUSE (python313 → match your system Python's version)
sudo zypper install python313-gobject typelib-1_0-Gtk-3_0 typelib-1_0-Gio-2_0 \
    girepository-1_0 typelib-1_0-AyatanaAppIndicator3-0_1 libayatana-appindicator3-1

# Debian / Ubuntu
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-glib-2.0 gir1.2-freedesktop \
    gir1.2-ayatanaappindicator3-0.1 libayatana-appindicator3-1 libgtk-3-0
```

*Downloaded releases need none of this* — the AppImage carries its own copy.

```bash
git clone https://github.com/milnet01/contact-list.git
cd contact-list
./run.sh
```

`run.sh` creates a virtual environment, updates dependencies once a day, and
starts the app (via `launcher.py`, which shows the tray icon; it opens no browser unless
the tray is unavailable). Or do it by hand:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Your data and backups

The app keeps everything in one folder, which it creates the first time it starts:

| Your OS | Folder |
|---------|--------|
| **Linux** | `~/.config/contact-list` (`~` is your home folder) |
| **Windows** | `C:\Users\<your name>\.config\contact-list` |
| **macOS** | `/Users/<your name>/.config/contact-list` |

Names that start with a dot are hidden on Linux and macOS. In the macOS Finder, choose
**Go → Go to Folder** and type the path.

The folder holds your contacts (`contacts.db`), a `photos` folder, and the Google sign-in if
you use sync.

**The app backs up your contacts and photos once a day** when you use it, into the `backups`
folder there. Under **Settings → Backup** you can see the copies, make one now, or restore one.
What you had before a restore is saved first, so you can undo it. The app keeps the newest 14
daily copies.

- **Keep a copy somewhere else too.** The backups are on the same disk as your contacts. Copy
  the newest `.zip` file to a USB stick now and then, and keep it private.
- **To move to another computer,** start the app there once, put the `.zip` file in its
  `backups` folder without renaming it, and restore it under **Settings → Backup**. Then connect
  to Google again if you use sync: a backup never holds your Google sign-in.
- **If the app does not start** because the contacts file is damaged, move every file whose name
  starts with `contacts.db` out of the folder. Start the app, which then has no contacts, and
  restore the newest backup.
- **To copy everything, the Google sign-in included,** quit the app and copy the whole folder. To
  use the copy, quit the app and put the folder back in the place shown above.

When you [run from source](#option-2--run-from-source-for-developers), `contacts.db` is in the
project folder instead, so copy that file too.

## Advanced settings

**Most people can skip this section:** everyday choices are on the app's **Settings** page.
These are *environment variables*, values given to a program as it starts. To set one, start
the app from a terminal, for example on Linux:

```bash
CONTACT_LIST_PORT=5010 ./Contact-List-x86_64.AppImage
```

or in the Windows Command Prompt:

```bat
set CONTACT_LIST_PORT=5010
Contact-List.exe
```

| Variable | Default | Description |
|----------|---------|-------------|
| `SECRET_KEY` | a generated key, saved in `~/.config/contact-list/secret_key` | Flask session signing key. Must be at least 32 characters; a shorter value is ignored with a warning. |
| `CONTACT_LIST_DB` | `contacts.db` next to the app (source) / under `~/.config/contact-list/` (downloaded app) | Path to the SQLite database file. Empty means the default. |
| `PORT` | unset | For a program that starts and stops local servers for you (a *process manager*): the port the app must use. Must be an integer 1024–65535; anything else is a startup error (the app exits non-zero rather than silently using another port). Overrides `CONTACT_LIST_PORT`. Unset or empty means "not supplied" and changes nothing. |
| `CONTACT_LIST_PORT` | `5002` | The number in the app's address, `http://localhost:5002`. Change it if another program already uses 5002. |
| `LWSM_MANAGED` | unset | Also for a process manager. Set to `1` to run without the system-tray icon and without opening a browser at start (headless). Settings then does not offer to restart or stop the server, since the process manager does that. Anything else, including unset, shows the tray as normal. It changes only what is shown. |

The database is created automatically on first run and is never committed to the
repository.

## Google Contacts sync (optional)

Google only lets an app read your contacts if the app is registered with Google. Contact List
does not come with a registration, so you make your own. It is a one-time setup:

1. **Start Contact List once**, so that its [data folder](#your-data-and-backups) exists.
2. In the [Google Cloud Console](https://console.cloud.google.com/), create a project and
   enable the **People API**.
3. Open **Google Auth platform** and set up the app. When it asks who the app is for, choose
   **Personal**: only your own Google account can then use it. If you are not offered
   Personal, choose **External**, then add your own email address under
   **Audience → Test users**. Google ends a test user's sign-in after seven days, so you
   would have to reconnect each week.
4. Under **Clients**, create a client of type **Desktop app** and download its JSON file
   straight away. Google shows the full secret only once.
5. Rename that file to `credentials.json` and put it in the data folder.
6. Open the app's **Google Sync** page and connect. A browser window asks you to allow
   access.

Your Google sign-in is saved as `token.json` in the data folder, never in the contacts
database. On Linux and macOS only your user account can read it.

**What a sync does:**

- **Contacts you add or edit here** are sent to Google.
- **Contacts added or edited on Google** are brought in here. One without a name gets its
  organization, email or phone as its name.
- **Every email and phone goes both ways, with its label.** A number you remove here is removed
  on Google, and one removed on Google is removed here. A number that has never been on Google
  is kept and sent.
- **Edited in both places since the last sync:** the newest edit wins.
- **Deleted here:** the contact stays on Google. Deletions are never sent. While it is in the
  trash, a sync does not bring it back. Once it has left the trash, a sync can: delete it on
  Google too if you want it gone.
- **Deleted on Google:** the next sync **moves it to the trash here too**. If you restore it, the
  next syncs put it back on Google. The exception is a contact you
  edited here since the last sync: it is kept, and the sync puts it back on Google. Delete it
  again if you meant to.

If you connected with an old version that could only read from Google, the Google Sync page
asks you to reconnect.

Contact List is an independent app. It is not made by, affiliated with or endorsed by
Google. Google Contacts is a Google product.

## Running the tests

```bash
source venv/bin/activate
python -m pytest tests/ -v
```

`./local-ci.sh` runs the exact checks GitHub CI does — ruff, mypy, djlint and the test
suite on every Python version GitHub tests, plus ESLint on the browser script. It
downloads any Python version you lack with [uv](https://docs.astral.sh/uv/), so install that
first. ESLint needs Node.js; `npm ci` installs it and its config into `node_modules/`.
The page-script tests need Chrome or Chromium.

## Under the hood

- **Security** — parameterized SQL, CSRF protection, autoescaped templates and a strict
  Content-Security-Policy. The server listens on this computer only.
- **Light footprint** — Flask + SQLite, vanilla HTML/CSS/JS, no build step, no ORM, no JS
  framework.

## Project layout

```
launcher.py       Entry point for the packaged apps AND ./run.sh (starts server, runs the tray icon)
app.py            Flask app factory; headless server when run directly (python app.py — no tray)
config.py         Environment-based configuration
db.py             SQLite connection management
models.py         Data access layer (plain functions, no ORM)
resources.py      Locates bundled files whether run from source or frozen
google_sync.py    Google People API integration
google_auth.py    Standalone OAuth helper
importer.py       Shared helpers for CSV and vCard import
vcard.py          vCard reader and writer
ics.py            Birthday calendar file writer
photos.py         Contact photo storage, checks and thumbnails
backup.py         Backups of the contacts and photos, and restoring one
phoneutil.py      Phone number formatting
tray.py           System-tray icon
browser.py        Opens the web browser, also from a packaged app
server_control.py Restart and shutdown from inside the app
settings.py       Per-user preferences
routes/           Contact, merge, trash, sync, import/export and settings pages
templates/        Jinja2 server-rendered views
static/           CSS and minimal JavaScript
migrations/       Sequential SQL schema migrations
packaging/        PyInstaller spec + per-OS build scripts (AppImage / .exe / .dmg)
tests/            Unit and route tests
DESIGN.md         Full design document and standards
```

See [DESIGN.md](DESIGN.md) for the architecture, data model, and security/efficiency
standards in detail.

## License

[MIT](LICENSE)
