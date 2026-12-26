<p align="center"><img src="docs/icon.svg" width="128" alt=""></p>

<h1 align="center">spo</h1>

**spo (sync-photo-organizer)** sorts the photos and videos from your phone into folders by year, place and event.
Made for folders synced by [Syncthing](https://syncthing.net) or a similar tool, but works with any folder.

An example with two phones that share one library. From phone A everything comes in. Phone B is full of everyday pictures,
so only its videos and its photos from trips do:

```
phone-a/                                        Family/2026/
  IMG_20260801_100000.jpg   Innsbruck      ->     Austria-Innsbruck-01.08-04.08/   busy days, named from GPS
  IMG_20260910_150000.jpg   no GPS         ->     Unnamed-10.09-11.09/             busy days without GPS
  IMG_20260103_170000.jpg                  ->     Misc-01.01-31.01/                the rest of January
  Wedding/IMG_20260516_140000.jpg          ->     Wedding-16.05/                   a folder you named yourself
  Screenshot_20260704_120000.jpg           ->   Family/to-sort/screenshots/        for you to look at

phone-b/
  IMG_20260802_110000.jpg   same trip      ->     Austria-Innsbruck-01.08-04.08/   joins the photos of phone A
  VID_20260310_180000.mp4                  ->     Misc-01.03-31.03/                all videos come in
  IMG_20260310_180500.jpg   ordinary day        stays on the phone
  IMG_20260803_090000.jpg   a receipt           stays on the phone, although it is from the trip
```

## Features

**Sorts by itself**
- **Trips and busy days** get a folder with country, town and dates, such as `Austria-Innsbruck-01.08-04.08`.
- **Late photos** join the folder of their days, also one you made or renamed yourself.
- **Folder names you chose** on the phone stay: `Wedding` becomes `2026/Wedding-16.05`.
- **Duplicates, smaller versions, screenshots and downloads** go to a separate folder for you to look at.

**Takes only what you want**
- **[Only photos from trips](#only-photos-from-trips)**, for a phone full of everyday pictures.
- **[Places](#places)** such as your shop can be left out, or give their name to a folder.
- **[Documents](#documents)**, receipts and notes are recognised in the picture and can stay on the phone.
- **Folders, names and file types** can be left out, and new photos wait until they are old enough.

**Keeps your photos safe**
- **Changes nothing until you allow it.** `plan` lists every file and where it would go.
- **Never overwrites, moves or deletes a file in your library,** and `undo` reverses a run.
- **Works offline.** Photos and GPS positions never leave your computer.

**Easy to run**
- **Several phones, one library,** each with its own settings, moved or copied.
- **Made for synced folders:** waits for files that may still be syncing, and leaves Syncthing's own files alone.
- **One file without packages,** except for the optional document check. Needs Linux or macOS and Python 3.11 or newer.

## Quick start

You need two existing folders: one with the photos, and one to sort them into. Put their paths into the `init` line:

```bash
mkdir -p ~/spo && cd ~/spo
curl -fLO https://github.com/styko/spo/releases/latest/download/spo.pyz
python3 -m venv venv                                        # Debian, Ubuntu: apt install python3-venv first
venv/bin/pip install onnxruntime pillow-heif                # only needed for exclude_documents
venv/bin/python spo.pyz init /photos/phone /photos/Family   # writes spo.toml
venv/bin/python spo.pyz get-model                           # 89 MB, only needed for exclude_documents
```

If pip finds no `onnxruntime`, your Python is too new for it, such as 3.15. Install an older one next to it (macOS:
`brew install python@3.13`), delete the folder `venv`, and create it with `python3.13 -m venv venv`.

`spo.toml` now has every setting with an explanation, most of them switched off with a `#`, and `dry_run = true`. Change what
you like, then look at what would happen. This changes nothing:

```bash
venv/bin/python spo.pyz plan
```

If you like the plan, make a backup, set `dry_run = false` in `spo.toml`, and run it:

```bash
venv/bin/python spo.pyz run
venv/bin/python spo.pyz undo state/journal-<time>.jsonl     # if you change your mind; run prints the exact name
```

To start it every evening by itself, see [Run it regularly](#run-it-regularly).

**By default photos are moved.** If the source is synced with your phone, they also disappear from the phone. Set
`mode = "copy"` to keep them there.

## Commands

| Command | What it does |
|---|---|
| `init <source> <target>` | Writes `spo.toml`; never overwrites one |
| `check` | Checks the settings and folder access |
| `plan` | Shows what would happen |
| `run` | Sorts once, now |
| `undo <journal>` | Reverses one run |
| `get-model` | Downloads the model for `exclude_documents` |

`plan` and `run` take `--job phone-a` to use only the job with that name. `--config <file>` before the command
uses another settings file.

## Settings

In `spo.toml` next to `spo.pyz`. Each `[[job]]` is a pair of folders; add as many as you like. Settings above the first
`[[job]]` count for all jobs. **Below a `[[job]]`, every setting except `state_dir` counts for that job only and wins.**

```toml
dry_run = true                        # false only after you have read a plan
target = "/photos/Family"             # several jobs can share a target

[[job]]
name = "phone-a"
source = "/photos/phone-a"
skip_without_gps = true
exclude_places = [
  { name = "Shop", at = "48.2082,16.3738", range = "200m" },
]
place_prefixes = [
  { name = "Cottage", at = "47.2692,11.4041", range = "2km" },
  { name = "Grandma", at = "48.3064,14.2858", range = "300m" },
]

[[job]]
name = "phone-b"
source = "/photos/phone-b"
target = "/photos/Work"               # wins over the target above
mode = "copy"
exclude_prefix = ["Screenshots/"]
```

| Setting | Default | Meaning |
|---|---|---|
| `name` | | Name of the job, for the log and `--job`. Every job needs its own |
| `source`, `target` | | The two folders, as full paths |
| `review` | `<target>/to-sort` | Folder for files you should look at |
| `dry_run` | `true` | `false` really moves or copies |
| `mode` | `"move"` | `"move"` or `"copy"` |
| `older_than_days` | `30` | Newer photos wait |
| `min_age_minutes` | `10` | Files changed in the last minutes wait; they may still be syncing |
| `exclude_prefix` | `[]` | Leave out folders and files whose name starts like this, at any level: `"Screenshots/"`, `"IMG_"` |
| `exclude_postfix` | `[]` | Leave out files that end like this: `".gif"`, `"_edited"` |
| `exclude_places` | `[]` | Leave out photos and videos taken at these places |
| `exclude_places_for` | `"all"` | `"photos"` leaves out only photos there, videos still come in |
| `exclude_documents` | `false` | `true` leaves out photos of [documents](#documents) |
| `existing_folders_only` | `"none"` | `"photos"`: take a photo only if the target has a folder for that day, see [below](#only-photos-from-trips). `"all"`: videos too |
| `existing_folders_ignore` | `[]` | Folders that `existing_folders_only` must not use: `"Home"`, `"Garden-19.06"` |
| `misc_names`, `unnamed_names` | `[]` | Other names your target uses for `Misc` and `Unnamed`; these folders stay in use |
| `skip_without_gps` | `false` | `true` leaves out every file without GPS |
| `place_prefixes` | `[]` | Put a name in front of the folders of these places |
| `keep_names` | `true` | Keep the names of source folders you named yourself |
| `state_dir` | `state` next to `spo.pyz` | Plans and undo journals |

The value of a job replaces the common one, it isn't added to it. An empty list `[]` switches a setting off for that job.
`check` shows what counts for each job. Two jobs can share a target, but their sources can't overlap: one would take what
the other leaves out. `*` and `?` don't work in the exclude lists.

### Order of the filters

Every file goes through these steps from top to bottom, and the first one that applies decides:

```
file in the source
  │
  ├─ hidden, or not a photo or video ─────────────────▶ stays in the source
  ├─ exclude_prefix, exclude_postfix ─────────────────▶ stays in the source
  ├─ min_age_minutes ─────────────────────────────────▶ waits for a later run
  ├─ skip_without_gps ────────────────────────────────▶ stays in the source
  ├─ exclude_places, exclude_places_for ──────────────▶ stays in the source
  ├─ existing_folders_only, existing_folders_ignore ──▶ stays in the source
  ├─ older_than_days ─────────────────────────────────▶ waits for a later run
  ├─ exclude_documents ───────────────────────────────▶ stays in the source
  ├─ duplicate or smaller version ────────────────────▶ review folder
  ├─ screenshot, download or no usable date ──────────▶ review folder
  ▼
sorted into the target
```

- One filter is enough: a photo from a trip still stays in the source if it was taken at an excluded place or shows a
  document.
- The document check is slow, so it comes late and only looks at photos that are left by then.
- With `mode = "copy"`, files that were copied before are skipped, and duplicates stay in the source.
- The [review folder](#review-folder) is for files that probably don't belong in your library.
- [Folder names](#folder-names) shows which folder the remaining files get.

### Review folder

spo never deletes a photo because it looks superfluous. It puts it into the review folder, `to-sort` in the target unless you
set `review`, and you decide.

| Folder | What lands there | How spo recognises it |
|---|---|---|
| `duplicates` | A file you already have | Exactly the same content, whatever its name or folder |
| `smaller-version` | A photo you already have in a larger file, such as a resized copy | Same file name, camera model and capture second, but the file isn't larger |
| `screenshots` | Screenshots | The file name contains "screenshot", also in German and Slovak |
| `unsure` | Probably downloads, memes and other received pictures | No camera and no capture date in the file, and no name that cameras use, such as `IMG_1234` |
| `no-date` | Photos and videos nobody can date | No date in the name or the file, and 20 or more such files share the same file time, so they were only copied then |

- **Duplicates and smaller versions** are searched for in the whole target and among the files of the same run. The copy in
  your library always stays where it is.
- spo keeps no list of your photos: it compares the files each time, so you can move and rename them in the target freely.
- A smaller version can also be your own crop or edit, so look before you delete.
- A file without a date but with a believable file time isn't put aside: it goes to `<year>/Misc-estimated`.
- Files from a folder you named yourself, such as `Wedding`, go to that event and not to `unsure` or `no-date`, as long as one
  of them has a date.
- Inside, files are sorted by the day they were taken, such as `duplicates/2026-08-02`, or are in `undated`. `no-date` keeps
  the folders of the source instead.
- Review folders, hidden files and the targets of other jobs aren't searched for duplicates.

### Places

- `at` is latitude and longitude, as you can copy them from a map. `range` is in `m` or `km`, and 200 m if left out.
- Photos from excluded places stay in the source. `plan` shows how many there were, by the name of the place.
- **Photos without GPS can't be recognised by place** and are sorted as usual, unless `skip_without_gps = true`. Then every
  file without GPS stays in the source, also screenshots, received pictures, and file types spo can't read GPS from (`png`,
  `webp`, `gif`, `bmp`, `avi`, `mkv`, `mpg`, `mpeg`, `mts`, `wmv`).
- Busy days at a place with a prefix get their own folder, such as `Cottage-Austria-Innsbruck-01.08-04.08`. The
  place with the most photos of a day decides for that day, and fewer than 5 photos go to `Misc`, or to the trip they were
  taken on. `check` names the nearest town of each place, and `plan` shows how many photos were taken there.

### Only photos from trips

Some phones hold thousands of everyday photos, and you only want those from trips. The folders in your target already say
when the trips were, so spo can use them as a filter. With `existing_folders_only = "photos"`, a photo comes in only if a named
folder covers the day it was taken, and it goes into that folder. All other photos stay in the source.

For the two phones at the top, the settings are:

```toml
target = "/photos/Family"

[[job]]
name = "phone-a"
source = "/photos/phone-a"

[[job]]
name = "phone-b"
source = "/photos/phone-b"
existing_folders_only = "photos"      # photos only from days that have a named folder, such as the trip
exclude_documents = true              # no receipts, papers and notes
```

Say the target has these folders:

```
2026/Mallorca-17.10-26.10
2026/Home-19.06
2026/Misc-01.11-30.11
```

| On the phone | What happens |
|---|---|
| Photo from 20 October | Goes to `Mallorca-17.10-26.10` |
| Photo from 5 November | Stays: `Misc` is for leftovers and doesn't count, and neither does `Unnamed` |
| Photo from 3 March | Stays: no folder covers that day |
| Photo from 19 June | Goes to `Home-19.06`, which you may not want: see `existing_folders_ignore` |
| Video from any day | Comes in as usual. With `"all"`, videos follow the same rule as photos |

**`existing_folders_ignore` names folders that must not let photos in.** `Home-19.06` was only a day at home, but it has a
name, so it counts like a trip. With `existing_folders_ignore = ["Home"]`, the photos from 19 June stay on the phone. `"Home"`
means every folder with that name, `"Home-19.06"` only this one.

- Only the date decides, not the place. A photo taken at home while others were in Mallorca goes to `Mallorca`, too.
- Folders can come from another job, or you create them yourself. The next run then takes the photos of those days.
- Folders longer than 21 days don't count, or 60 days if spo named them.

### Documents

`exclude_documents = true` leaves photos of papers, receipts and notes in the source. It needs the two packages and the model
from the [quick start](#quick-start), and spo must be started with `venv/bin/python`.

- The pictures are checked on your computer. Only `get-model` uses the internet. `onnxruntime` would send usage data to
  Microsoft, so spo switches that off.
- **It is an estimate.** Check the plan first: it lists every document. If spo isn't sure, the picture counts as a photo.
- This check comes last and looks at each photo only once, when it is old enough to be moved. So mostly the first run
  takes longer. Videos, raw files, `gif` and screenshots aren't checked.
- While a package or the model is missing, the job doesn't run.

## Run it regularly

The scheduler of your system starts spo, here every evening at 20:00. Both examples expect it in `~/spo`, as in the quick
start. Try `run` by hand first.

**Linux**, with a systemd timer:

```bash
mkdir -p ~/.config/systemd/user
cat > ~/.config/systemd/user/spo.service <<'EOF'
[Unit]
Description=Sort new photos

[Service]
Type=oneshot
WorkingDirectory=%h/spo
ExecStart=%h/spo/venv/bin/python spo.pyz run
EOF
cat > ~/.config/systemd/user/spo.timer <<'EOF'
[Unit]
Description=Sort new photos every evening

[Timer]
OnCalendar=*-*-* 20:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
systemctl --user daemon-reload
systemctl --user enable --now spo.timer
loginctl enable-linger                      # also when you aren't logged in
```

See the next start with `systemctl --user list-timers spo.timer`, and the log with `journalctl --user -u spo.service`.

**macOS**, with launchd:

```bash
mkdir -p ~/Library/LaunchAgents
cat > ~/Library/LaunchAgents/spo.plist <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>spo</string>
  <key>WorkingDirectory</key><string>$HOME/spo</string>
  <key>ProgramArguments</key>
  <array>
    <string>$HOME/spo/venv/bin/python</string>
    <string>spo.pyz</string>
    <string>run</string>
  </array>
  <key>StartCalendarInterval</key>
  <dict><key>Hour</key><integer>20</integer><key>Minute</key><integer>0</integer></dict>
  <key>StandardOutPath</key><string>$HOME/spo/spo.log</string>
  <key>StandardErrorPath</key><string>$HOME/spo/spo.log</string>
</dict>
</plist>
EOF
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/spo.plist
```

The log is `~/spo/spo.log`. Turn it off with `launchctl bootout gui/$(id -u)/spo`. If the log says `Operation not permitted`,
macOS protects that folder: allow the Python program under Privacy & Security > Full Disk Access.

For different times, create one timer per job, with `run --job phone-a`. Leave enough time between them: only one run can work
at a time, and a second one stops with an error.

With Syncthing, run spo on one device only and as the user Syncthing runs as. That user must be able to write to the source
folders, too. If you don't want the review folder on your other devices, put it outside the synced folders.

## Which files are taken

| Kind | File types |
|---|---|
| Photos | `jpg`, `jpeg`, `heic`, `heif`, `png`, `webp`, `gif`, `bmp`, `tif`, `tiff`, `dng`, `nef`, `cr2`, `arw` |
| Videos | `mp4`, `mov`, `m4v`, `3gp`, `avi`, `mkv`, `mpg`, `mpeg`, `mts`, `wmv` |

Everything else stays in the source, including hidden files, symlinks and Syncthing's own files.

## Folder names

The first matching row wins.

| File | Goes to |
|---|---|
| Identical to a file anywhere in the target | `to-sort/duplicates`; in copy mode it is skipped |
| Smaller version of another photo | `to-sort/smaller-version` |
| Screenshot | `to-sort/screenshots` |
| In a source folder you named yourself | `<year>/<Your-name>-<dates>` |
| Probably a meme or download | `to-sort/unsure` |
| Without a capture date | `<year>/Misc-estimated`, or `to-sort/no-date` if the file time is no help either |
| From a day that an existing folder covers (up to 21 days long, or 60 if spo named it) | That folder |
| **Busy days:** 5+ files, 3+ a day, gaps up to 2 days, up to 60 days | `<year>/<Country>-<Town>-<dates>` |
| Anything else | `<year>/Misc-<whole month>` |

- [Review folder](#review-folder) explains everything that goes to `to-sort`.
- Busy days are split where the country changes, and around places with a prefix. A trip in your own country can include
  busy days at home around it.
- Country and town are estimated from town centres, so they can be wrong close to a border. The town is the largest within
  15 km. Without a main town only the country is used, without a main country `Unnamed`.
- You can rename any folder. Keep the dates, and later photos from those days still go there.

## Safety

- **Files already in the target are never moved, changed or deleted.** Only `undo` removes files there, and only those that
  its run added and nobody changed since.
- A taken file name gets ` (2)`. Copies are verified before a source file is deleted.
- Undo skips files that were changed or renamed since, also when you renamed their folder, and files that a later run moved.
- After a crash or a power cut, the next run cleans up: hidden files called `.spo-…` get their name back, and half copies
  called `.syncthing.spo-…` are deleted. A photo can then show up once more as a duplicate, but none is lost.
- Busy days wait until all of their photos are old enough. So do folders you named, if they cover up to 21 days.
- A missing folder stops the job. So does a target that had files in an earlier `plan` or `run` and is empty now, or that is
  no longer a disk of its own. **Before the first run, check that the target disk is mounted.**
- Tested on ext4 and APFS. A disk that can't rename files without the risk of overwriting others stops the job; some FAT,
  exFAT and network disks are like that.
- Sidecar files such as `.xmp` and `.aae` stay in the source.
- If the Syncthing folder is "receive only", "Revert Local Changes" brings moved photos back.

## Problems

| What you see | What to do |
|---|---|
| `DRY RUN` | Set `dry_run = false` |
| Many files `held back` | They are too new, see `older_than_days` and `min_age_minutes` |
| `Unnamed`, or the wrong town | No GPS or no clear place. Rename the folder and keep the dates. |
| `is the disk mounted?` | Mount it. If you emptied or replaced the folder yourself, delete the file named in the message. |
| `folder does not exist` | Mount the disk or fix the path; spo doesn't create sources and targets |

## Development

```bash
uv run --no-project --with-requirements requirements-dev.txt python -m pytest -q tests
python3 -I scripts/build_release.py dist     # builds spo.pyz
```

To release, raise `__version__` in `spo/__init__.py` and push a tag with the same number, such as `v1.2.0`.

## License

[MIT](LICENSE). The place list `spo/places.tsv.gz` is a shortened version of [GeoNames](https://www.geonames.org) data under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); keep this credit if you pass it on.
`exclude_documents` uses [CLIP](https://github.com/openai/CLIP) by OpenAI (MIT) in the version of
[Xenova](https://huggingface.co/Xenova/clip-vit-base-patch32).
