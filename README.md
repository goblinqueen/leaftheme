# LeafTheme

Python tools for [WordTheme](http://wordtheme.soregainochi.com/) dictionaries (`.wt` files), for all types of cursed uses.

WordTheme is an Android vocabulary app that can sync its dictionary to Google Drive. LeafTheme works on that same file. You can use as much of it as you need:

1. [**Read and edit `.wt` files**](#1-read-and-edit-wt-files) from Python. No Google account needed.
2. [**Sync with Google Drive**](#2-sync-with-google-drive) from your own scripts, merging with changes made on the phone.
3. [**Run the web UI**](#3-run-the-web-ui) a wab UI on top for my Russian-Finnish tasks, set up for Heroku deployment. Can be used as an example.

This is an unofficial project. The file format was worked out from files the app produces, so **keep a backup of your `.wt` before writing to it**.

## Install

Written for Python 3.12. There is no PyPI package: clone the repo and run your scripts from its root, or add the root to `PYTHONPATH`.

```bash
git clone https://github.com/goblinqueen/leaftheme.git
cd leaftheme
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

You may not need all the requirements:

| Module | What it does | Needs |
|---|---|---|
| `leaftheme/dictionary.py` | Themes, words and notes | Standard library; `rapidfuzz` for `search()` |
| `leaftheme/drive.py` | Reads and builds `.wt` archives, talks to Drive | `google-auth`, `google-api-python-client` |
| `leaftheme/store.py`, `leaftheme/sync.py` | Change log, sync and merge | Same as `drive.py` |
| `leaftheme/main.py` | Flask web UI | Everything |

## 1. Read and edit `.wt` files

If sync is on in the app, your dictionary is the `.wt` file in the `WordTheme` folder of your Google Drive. Download it, then:

```python
import json
from pathlib import Path

from leaftheme.dictionary import Dictionary
from leaftheme.drive import read_wt

d = Dictionary(json.loads(read_wt(Path('my.wt').read_bytes())))

print(len(d.words), 'words in', len(d.themes), 'themes')

for theme in d.themes.values():
    for word in theme.words.values():
        print(theme.name, word.word, word.translation, sep='\t')

for score, word, theme_id, theme_name in d.search('kissa'):
    print(round(score), word.word, word.translation, theme_name)
```

`d.words` and `d.themes` are dicts keyed by integer `id`. Those ids can change, so use `uid` to refer to a word across files.

`search()` is fuzzy and returns up to 10 results. A query containing Cyrillic searches translations; anything else searches words.

### Make changes

Change words through the methods below rather than by setting attributes. They update the modification dates, without which the phone ignores the change, and record the change for [sync](#2-sync-with-google-drive).

```python
import json
from pathlib import Path

from leaftheme.dictionary import Dictionary, REMOVED_WORD, removed_line
from leaftheme.drive import build_wt, read_wt

d = Dictionary(json.loads(read_wt(Path('my.wt').read_bytes())))

theme = d.ensure_theme('Animals')                 # finds it, or creates it
word = d.add_word(theme.id, 'kissa', 'cat')
d.edit_word(word.id, translation='cat, kitty')
d.add_note(word.id, 4, 'Kissa istuu ikkunalla.')  # 4 = Examples, see NOTE_TYPES

# The phone only deletes what is listed in removed.txt
removed = ''
old = d.find_spelling('koira')
if old:
    d.remove_word(old.id)
    removed += removed_line(REMOVED_WORD, old.uid)

data = json.dumps(d.to_dict(), ensure_ascii=False, separators=(',', ':'))
Path('my-edited.wt').write_bytes(build_wt(data.encode('utf-8'), removed.encode('utf-8')))
```

Also available: `move_word`, `edit_note`, `remove_note`, `add_theme`, `word_by_uid`, `theme_by_name`. `add_word` does not check for duplicates, so call `find_spelling` first if you care.

### File format

A `.wt` file is a ZIP with two files:

- **`dictionary.txt`**: compact JSON.
- **`removed.txt`**: deletions, one `<kind>;<uid>;<timestamp>` per line. Kind is `1` for a word, `2` for a note group, `3` for a note.

| In `dictionary.txt` | Contents |
|---|---|
| `libelle`, `identifier`, `version`, `dm` | Title, dictionary id, format version, modified date |
| `ltheme` | Themes: `id`, `uid`, `l` (name), `dm` |
| `lword` | Words: `id`, `uid`, `m` (word), `t` (translation), `dc` (created), `dm` (modified) |
| `lword[].gcl` | Notes, grouped by type: `[{uid, t, i, dm, lcw: [{uid, l, i, dm}]}]`, where `t` is the type, `i` the position and `l` the text |
| `lword[].tm`, `ca`, `di`, `dr` | The app's own review data. Leave it alone |
| `listAssoWT` | Which theme each word is in: `t` (theme id), `w` (word id) |

If you write these files without this library, watch out for:

- **ZIP flags**: Android can't read archives straight from Python's `zipfile`. `build_wt()` patches them.
- **Timestamps**: UTC with exactly three decimals and a `Z`, as in `2026-01-31T12:00:00.000Z`.
- **Extra keys**: the app drops any key it doesn't know, so you can't store your own data in there.

## 2. Sync with Google Drive

### Set up Google credentials

You need your own OAuth client. In the [Google Cloud console](https://console.cloud.google.com/):

1. Create a project and enable the **Google Drive API**.
2. Configure the OAuth consent screen. While the app is in testing, add your Google account as a test user.
3. Create an OAuth client ID of type **Web application** with these authorized redirect URIs:
   - `http://localhost:8090/` for the script below
   - `http://127.0.0.1:8080/oauth2callback` for the local web UI
   - `https://<your-domain>/oauth2callback` if you deploy the web UI
4. Set the client ID and secret as environment variables:

```bash
export G_CLIENT_ID=...
export G_CLIENT_SECRET=...
```

```powershell
$env:G_CLIENT_ID = "..."
$env:G_CLIENT_SECRET = "..."
```

LeafTheme asks for full Drive access, because the narrower `drive.file` scope can't see a file created by another app. For an external app in testing, Google expires the login after 7 days, and you have to sign in again.

### Sync from a script

This signs you in through the browser the first time, then keeps a local copy in `my-dictionary/`:

```python
import json
import os
from pathlib import Path

from google_auth_oauthlib.flow import InstalledAppFlow

from leaftheme import drive, store
from leaftheme.dictionary import Dictionary
from leaftheme.sync import sync

SESSION = 'my-dictionary'
TOKEN = Path('token.json')  # gives access to your Drive: keep it private, don't commit it


def login():
    flow = InstalledAppFlow.from_client_config({'web': {
        'client_id': os.environ['G_CLIENT_ID'],
        'client_secret': os.environ['G_CLIENT_SECRET'],
        'auth_uri': 'https://accounts.google.com/o/oauth2/auth',
        'token_uri': drive.TOKEN_URI,
    }}, scopes=['https://www.googleapis.com/auth/drive'])
    credentials = flow.run_local_server(port=8090, prompt='consent')
    TOKEN.write_text(json.dumps(drive.credentials_to_session(credentials)))


def run_sync():
    if not TOKEN.exists():
        login()
    try:
        return sync(drive.Drive(json.loads(TOKEN.read_text())), SESSION)
    except drive.NeedsLogin:  # expired or revoked
        login()
        return sync(drive.Drive(json.loads(TOKEN.read_text())), SESSION)


run_sync()  # get the latest copy

path = os.path.join(SESSION, 'dictionary.txt')
with open(path, encoding='utf-8') as f:
    d = Dictionary(json.load(f))

if not d.find_spelling('kissa'):
    d.add_word(d.ensure_theme('Animals').id, 'kissa', 'cat')

# Save the dictionary and log the changes, so that sync knows what to upload
store.atomic_write(path, json.dumps(d.to_dict(), ensure_ascii=False, separators=(',', ':')))
store.append_ops(SESSION, d.ops)

result = run_sync()
print(result.wt)  # unchanged, pulled, pushed or merged
for s in result.skipped:
    print('Not applied:', s.op, s.reason)
```

If you delete words or notes, also append their `removed_line(...)` to `removed.txt` in the session folder before syncing. `remove_note` returns the `(kind, uid)` pairs to write.

### How sync decides

It looks for the newest `.wt` in a folder named `WordTheme` at the top level of your Drive, and compares it with the version you last synced:

| Drive changed | You changed | Result |
|---|---|---|
| no | no | Nothing |
| yes | no | Drive's copy replaces the local one |
| no | yes | The local copy is uploaded |
| yes | yes | Your changes are replayed on top of Drive's copy, which is then uploaded |

When both sides changed the same thing, Drive wins and your change is returned in `result.skipped`.

Errors are `drive.NeedsLogin` (sign in again), `drive.DriveMissing` (no folder or `.wt` found) and `drive.DriveFailure` (anything else).

## 3. Run the web UI

The UI loads its dictionary from Drive, so do the [Google setup](#set-up-google-credentials) first. It also needs `SECRET_KEY`, a long random string that signs the session cookie:

```bash
export SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))")
python wsgi.py
```

```powershell
$env:SECRET_KEY = python -c "import secrets; print(secrets.token_hex(32))"
python wsgi.py
```

Keep the same value between runs, or you'll be logged out. Open http://127.0.0.1:8080 (not `localhost`, which wouldn't match the redirect URI) and choose **Load Dictionary**.

### Deploy

The repo is ready for Heroku: the `Procfile` runs `gunicorn wsgi:app`. Set `SECRET_KEY`, `G_CLIENT_ID` and `G_CLIENT_SECRET` under Settings → Config Vars.

On any host:

- **Use HTTPS.** The session cookie is signed but not encrypted, and it holds your Google tokens.
- **Behind a proxy**, gunicorn must trust its `X-Forwarded-Proto` header (see `FORWARDED_ALLOW_IPS`), or the OAuth redirect URI will start with `http://`.
- **Local files are working copies.** Each session gets a UUID-named folder in the working directory. If a restart wipes it, the browser restores the last synced state, but unsynced edits are lost.
