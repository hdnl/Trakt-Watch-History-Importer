# Trakt Watch History Importer

Import a plain-text watch list into your [Trakt.tv](https://trakt.tv) watched history.

Useful if you've been keeping a personal log of movies and shows (in a notes app, spreadsheet, etc.) and want to backfill your Trakt profile.

## Features

- **Simple text format** — just month headers and titles, one per line
- **Auto-detection** — figures out if a title is a movie or TV show
- **Season/episode support** — mark specific seasons or episode ranges
- **Fuzzy matching** — handles minor title differences between your list and Trakt
- **Year disambiguation** — add `(2022)` to avoid matching the wrong title
- **Slug overrides** — manually map problem titles to the correct Trakt entry
- **Dry run mode** — preview all matches before committing
- **Watched dates** — sets the watched date to the 15th of the listed month

## Quick Start

### 1. Create a Trakt API app

Go to [trakt.tv/oauth/applications](https://trakt.tv/oauth/applications) and create a new app:
- **Redirect URI:** `urn:ietf:wg:oauth:2.0:oob`
- **Permissions:** leave `/checkin` and `/scrobble` unchecked

### 2. Set credentials

Create a `.env` file next to the script:

```
TRAKT_CLIENT_ID=your_client_id_here
TRAKT_CLIENT_SECRET=your_client_secret_here
```

Or use environment variables:

```bash
export TRAKT_CLIENT_ID="your_client_id"
export TRAKT_CLIENT_SECRET="your_client_secret"
```

### 3. Create your watchlist

Create a text file (e.g., `watchlist.txt`):

```
December 2023
In Bruges
Parasite
Arrested Development

January 2024
White Lotus, Season 1
Poor Things
Living (2022)
Veep, Episodes 1-3
```

### 4. Run

```bash
pip install requests

# Preview matches first
python3 trakt_import.py watchlist.txt --dry-run

# Import for real
python3 trakt_import.py watchlist.txt
```

## Watchlist Format

### Month headers

```
January 2024
February 2024
```

### Basic titles

```
Parasite
In Bruges
```

Bare titles are searched as both movies and shows, and the best match is used.

### Season/episode markers

```
Breaking Bad, Season 1
Breaking Bad, Seasons 1-3
Veep, Episodes 1-3
Veep, Season 2, Episodes 1-3
```

### Year hints

```
Living (2022)
Men (2022)
The Gift (2015)
```

### Type hints

```
Watchmen Animated [movie]
The Gentlemen [show]
```

### Notes (ignored by parser)

```
Society of the Snow (unfinished)
Mulholland Drive (first half)
```

### Comments

```
# This line is skipped
```

## Slug Overrides

If Trakt search keeps returning the wrong result for a title, create `slug_overrides.txt` next to the script:

```
Silo (show) = silo
The Sopranos (show) = the-sopranos
Men (movie) = men-2022
```

Find the correct slug from the Trakt URL — e.g., `https://trakt.tv/shows/silo` → `silo`.

See `slug_overrides_example.txt` for a template.

## Tips

- **Always dry-run first.** Check the output for `*** Low confidence match ***` warnings and `NOT FOUND` entries.
- **Add slug overrides** for any persistent mismatches rather than tweaking the title in your list.
- **Trakt deduplicates**, so running the script twice won't create duplicate history entries.
- **Rate limited** to ~2 req/sec to stay under Trakt's API limits. A list of ~170 entries takes about 5 minutes.

## Requirements

- Python 3.7+
- `requests` (`pip install requests`)
