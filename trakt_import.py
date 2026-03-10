#!/usr/bin/env python3
"""
Trakt Watch History Importer
=============================
Imports a plain-text chronological watch list into your Trakt.tv watched history.

SETUP:
  1. Go to https://trakt.tv/oauth/applications → create a new app.
     - Redirect URI: urn:ietf:wg:oauth:2.0:oob
     - Permissions: leave /checkin and /scrobble unchecked
  2. Set your credentials via environment variables:
       export TRAKT_CLIENT_ID="your_client_id"
       export TRAKT_CLIENT_SECRET="your_client_secret"
     Or create a .env file in the same directory (see below).
  3. Create a watchlist.txt file (see FORMAT below).
  4. Run:
       python3 trakt_import.py watchlist.txt --dry-run   # preview matches
       python3 trakt_import.py watchlist.txt              # import for real

CREDENTIALS (.env file):
  Create a file called .env next to this script:
    TRAKT_CLIENT_ID=abc123...
    TRAKT_CLIENT_SECRET=xyz789...

WATCHLIST FORMAT:
  The input file is a simple text list organized by month. Month headers
  are lines like "January 2024" or "March 2025". Everything else is a title.

  Titles are auto-detected as movies or TV shows via Trakt search. To help
  the parser, you can add optional hints:

    Season/episode markers (triggers TV show mode):
      Breaking Bad, Season 1           → marks season 1 as watched
      Breaking Bad, Seasons 1-3        → marks seasons 1, 2, 3
      Breaking Bad, Season 1-3         → same thing
      Veep, Episodes 1-3               → marks S01E01-E03
      Veep, Season 2, Episodes 1-3     → marks S02E01-E03
      Dark Winds, Episode 1-2          → marks S01E01-E02

    Year hints (for disambiguation):
      Living (2022)                     → searches for the 2022 film specifically
      Men (2022)                        → avoids matching wrong "Men" title
      The Gift (2015)                   → disambiguates from other films

    Type hints (force movie or show):
      Watchmen Animated [movie]         → forces movie search
      The Gentlemen [show]              → forces TV show search

    Notes (ignored by parser, for your reference):
      Society of the Snow (unfinished)  → "unfinished" is treated as a note
      Mulholland Drive (first half)     → same
      # This is a comment                → lines starting with # are skipped

  Bare titles with no markers are searched as both movie and show, and the
  best match is used.

EXAMPLES:
  December 2023
  In Bruges
  Parasite
  Arrested Development

  January 2024
  White Lotus, Season 1
  Poor Things
  Living (2022)
  Veep, Episodes 1-3

  February 2024
  Breaking Bad, Seasons 1-3
  The Gift (2015)
  Watchmen Animated [movie]

SLUG OVERRIDES:
  If Trakt search consistently returns the wrong result for a title, you can
  create a file called slug_overrides.txt next to this script:

    Silo = silo
    The Sopranos = the-sopranos
    Men (movie) = men-2022
    Rome (show) = rome

  Format: "Title" or "Title (type)" = trakt-slug

REQUIREMENTS:
  pip install requests
"""

import requests
import time
import os
import webbrowser
import sys
import re
import argparse
from pathlib import Path


TRAKT_BASE = "https://api.trakt.tv"
REDIRECT_URI = "urn:ietf:wg:oauth:2.0:oob"

MONTHS = {
    "january": 1, "february": 2, "march": 3, "april": 4,
    "may": 5, "june": 6, "july": 7, "august": 8,
    "september": 9, "october": 10, "november": 11, "december": 12,
}


# ---------------------------------------------------------------------------
# Credential loading
# ---------------------------------------------------------------------------

def load_credentials():
    """Load Trakt API credentials from env vars or .env file."""
    client_id = os.environ.get("TRAKT_CLIENT_ID")
    client_secret = os.environ.get("TRAKT_CLIENT_SECRET")

    if not client_id or not client_secret:
        env_path = Path(__file__).parent / ".env"
        if env_path.exists():
            for line in env_path.read_text().splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    key, val = key.strip(), val.strip().strip("'\"")
                    if key == "TRAKT_CLIENT_ID":
                        client_id = val
                    elif key == "TRAKT_CLIENT_SECRET":
                        client_secret = val

    if not client_id or not client_secret:
        print("=" * 60)
        print("ERROR: Trakt API credentials not found!")
        print()
        print("Option 1 — Environment variables:")
        print('  export TRAKT_CLIENT_ID="your_client_id"')
        print('  export TRAKT_CLIENT_SECRET="your_client_secret"')
        print()
        print("Option 2 — .env file (same directory as this script):")
        print("  TRAKT_CLIENT_ID=your_client_id")
        print("  TRAKT_CLIENT_SECRET=your_client_secret")
        print()
        print("Get credentials at: https://trakt.tv/oauth/applications")
        print("  → Create app → Redirect URI: urn:ietf:wg:oauth:2.0:oob")
        print("=" * 60)
        sys.exit(1)

    return client_id, client_secret


# ---------------------------------------------------------------------------
# Watchlist parser
# ---------------------------------------------------------------------------

def parse_watchlist(filepath):
    """
    Parse a plain-text watchlist file into structured entries.

    Returns list of dicts with keys:
      title, media_type, month, year, seasons, episodes, year_hint, note
    """
    entries = []
    current_month = None
    current_year = None

    with open(filepath, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue

            # Check for month header
            month_match = re.match(
                r"^(january|february|march|april|may|june|july|august|"
                r"september|october|november|december)\s+(\d{4})\s*$",
                line, re.IGNORECASE,
            )
            if month_match:
                current_month = MONTHS[month_match.group(1).lower()]
                current_year = int(month_match.group(2))
                continue

            if current_month is None:
                continue

            entry = _parse_title_line(line, current_month, current_year)
            if entry:
                entries.append(entry)

    return entries


def _parse_title_line(line, month, year):
    """Parse a single title line into a structured entry dict."""
    title = line
    media_type = "auto"
    seasons = None
    episodes = None
    year_hint = None
    note = None

    # Extract [movie] or [show] type hint
    m = re.search(r"\[\s*(movie|show)\s*\]\s*$", title, re.IGNORECASE)
    if m:
        media_type = m.group(1).strip().lower()
        title = title[: m.start()].strip()

    # Extract (year) — must be 4 digits, plausible range
    m = re.search(r"\((\d{4})\)\s*$", title)
    if m and 1900 <= int(m.group(1)) <= 2100:
        year_hint = int(m.group(1))
        title = title[: m.start()].strip()

    # Extract (note) — anything in parens that isn't a year
    m = re.search(r"\(([^)]+)\)\s*$", title)
    if m and not re.match(r"^\d{4}$", m.group(1).strip()):
        note = m.group(1).strip()
        title = title[: m.start()].strip()

    # Season + optional episode: ", Season(s) X(-Y)(, Episode(s) X(-Y))"
    m = re.search(
        r",\s*seasons?\s+(\d+)(?:\s*[-–&,]\s*(\d+))?"
        r"(?:\s*,?\s*episodes?\s+(\d+)(?:\s*[-–&,]\s*(\d+))?)?\s*$",
        title,
        re.IGNORECASE,
    )
    if m:
        s_start = int(m.group(1))
        s_end = int(m.group(2)) if m.group(2) else s_start
        seasons = list(range(s_start, s_end + 1))

        if m.group(3):
            e_start = int(m.group(3))
            e_end = int(m.group(4)) if m.group(4) else e_start
            episodes = list(range(e_start, e_end + 1))
            media_type = "show-episodes"
        else:
            media_type = "show-season"

        title = title[: m.start()].strip()
    else:
        # Standalone episode marker: ", Episode(s) X(-Y)"
        m = re.search(
            r",?\s*episodes?\s+(\d+)(?:\s*[-–&,]\s*(\d+))?\s*$",
            title,
            re.IGNORECASE,
        )
        if m:
            e_start = int(m.group(1))
            e_end = int(m.group(2)) if m.group(2) else e_start
            episodes = list(range(e_start, e_end + 1))
            seasons = [1]
            media_type = "show-episodes"
            title = title[: m.start()].strip()

    title = title.rstrip(",").strip()

    return {
        "title": title,
        "media_type": media_type,
        "month": month,
        "year": year,
        "seasons": seasons,
        "episodes": episodes,
        "year_hint": year_hint,
        "note": note,
    }


# ---------------------------------------------------------------------------
# Slug overrides
# ---------------------------------------------------------------------------

def load_slug_overrides():
    """
    Load slug_overrides.txt if present.

    Format:  Title = trakt-slug
         or: Title (movie) = trakt-slug
         or: Title (show) = trakt-slug
    """
    overrides = {}
    path = Path(__file__).parent / "slug_overrides.txt"
    if not path.exists():
        return overrides

    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue

        key_part, slug = line.split("=", 1)
        key_part, slug = key_part.strip(), slug.strip()

        m = re.search(r"\((movie|show)\)\s*$", key_part, re.IGNORECASE)
        if m:
            mtype = m.group(1).lower()
            name = key_part[: m.start()].strip()
            overrides[(name, mtype)] = slug
        else:
            overrides[(key_part, "movie")] = slug
            overrides[(key_part, "show")] = slug

    return overrides


# ---------------------------------------------------------------------------
# Trakt API helpers
# ---------------------------------------------------------------------------

def get_headers(client_id, access_token=None):
    headers = {
        "Content-Type": "application/json",
        "trakt-api-version": "2",
        "trakt-api-key": client_id,
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def authenticate(client_id, client_secret):
    auth_url = (
        f"https://trakt.tv/oauth/authorize?response_type=code"
        f"&client_id={client_id}&redirect_uri={REDIRECT_URI}"
    )
    print("\n=== Trakt Authentication ===")
    print(f"1. Opening browser to authorize...")
    print(f"   {auth_url}")
    print("2. Authorize the app and copy the code shown.\n")

    webbrowser.open(auth_url)
    code = input("Paste the authorization code here: ").strip()

    resp = requests.post(
        f"{TRAKT_BASE}/oauth/token",
        json={
            "code": code,
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": REDIRECT_URI,
            "grant_type": "authorization_code",
        },
        headers={"Content-Type": "application/json"},
    )

    if resp.status_code != 200:
        print(f"Authentication failed: {resp.status_code} — {resp.text}")
        sys.exit(1)

    print("Authentication successful!\n")
    return resp.json()["access_token"]


# ---------------------------------------------------------------------------
# Search & matching
# ---------------------------------------------------------------------------

def _normalize(s):
    """Lowercase, strip punctuation/articles for comparison."""
    s = s.lower().strip()
    s = re.sub(r"[''\",:!\?\.\-–—&]", "", s)
    s = re.sub(r"^(the|a|an)\s+", "", s)
    return re.sub(r"\s+", " ", s).strip()


def _title_similarity(a, b):
    """Word-overlap similarity between 0 and 1."""
    an, bn = _normalize(a), _normalize(b)
    if an == bn:
        return 1.0
    if an in bn or bn in an:
        return 0.85
    wa, wb = set(an.split()), set(bn.split())
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _lookup_by_slug(slug, media_type, headers):
    endpoint = "movies" if media_type == "movie" else "shows"
    resp = requests.get(f"{TRAKT_BASE}/{endpoint}/{slug}", headers=headers)
    time.sleep(0.3)
    return resp.json() if resp.status_code == 200 else None


def _search_and_rank(query, search_type, headers, year_hint=None):
    """Search Trakt, score results by title similarity + year. Returns (item, score)."""
    resp = requests.get(
        f"{TRAKT_BASE}/search/{search_type}",
        params={"query": query, "type": search_type},
        headers=headers,
    )
    time.sleep(0.5)

    if resp.status_code != 200 or not resp.json():
        return None, 0

    original_title = re.sub(r"\s+\d{4}$", "", query)

    best_item, best_score = None, -1
    for r in resp.json():
        item = r.get(search_type, {})
        sim = _title_similarity(original_title, item.get("title", ""))
        found_year = item.get("year")

        bonus = 0.15 if (year_hint and found_year == year_hint) else 0.0
        penalty = 0.2 if (year_hint and found_year and abs(found_year - year_hint) > 5) else 0.0
        score = sim + bonus - penalty

        if score > best_score:
            best_item, best_score = item, score

    if best_item and _title_similarity(original_title, best_item.get("title", "")) < 0.4:
        print(
            f"  *** Low confidence match (sim={_title_similarity(original_title, best_item.get('title', '')):.2f}): "
            f"'{best_item.get('title')}' — may be wrong ***"
        )

    return best_item, best_score


def search_trakt(title, search_type, headers, slug_overrides, year_hint=None):
    """
    Search Trakt with fuzzy matching, slug overrides, and retry-with-year.

    search_type: "movie", "show", or "auto"
    Returns (result_dict, matched_type) or (None, None).
    """
    types_to_try = [search_type] if search_type != "auto" else ["movie", "show"]

    # 1. Slug overrides
    for t in types_to_try:
        if (title, t) in slug_overrides:
            slug = slug_overrides[(title, t)]
            print(f"  Using slug override: {slug}")
            result = _lookup_by_slug(slug, t, headers)
            if result:
                return result, t

    # 2. Primary search
    best, best_score, best_type = None, -1, None
    for t in types_to_try:
        item, score = _search_and_rank(title, t, headers, year_hint)
        if item and score > best_score:
            best, best_score, best_type = item, score, t

    if best and best_score >= 0.4:
        return best, best_type

    # 3. Retry with year appended
    if year_hint:
        print(f"  Retrying with year: '{title} {year_hint}'")
        for t in types_to_try:
            item, score = _search_and_rank(f"{title} {year_hint}", t, headers, year_hint)
            if item and score > best_score:
                best, best_score, best_type = item, score, t

    if best:
        return best, best_type

    return None, None


# ---------------------------------------------------------------------------
# Sync helpers
# ---------------------------------------------------------------------------

def _get_season_episodes(show_trakt_id, season_num, headers):
    resp = requests.get(
        f"{TRAKT_BASE}/shows/{show_trakt_id}/seasons/{season_num}",
        headers=headers,
    )
    time.sleep(0.3)
    if resp.status_code != 200:
        print(f"  Could not fetch S{season_num:02d} episodes: {resp.status_code}")
        return []
    return [(ep["season"], ep["number"]) for ep in resp.json()]


def _build_watched_at(month, year):
    return f"{year}-{month:02d}-15T20:00:00.000Z"


def _sync_history(payload, headers):
    resp = requests.post(f"{TRAKT_BASE}/sync/history", json=payload, headers=headers)
    time.sleep(0.5)
    if resp.status_code == 201:
        added = resp.json().get("added", {})
        print(f"  -> Added: {added.get('movies', 0)} movies, {added.get('episodes', 0)} episodes")
    else:
        print(f"  -> Sync failed: {resp.status_code} — {resp.text}")
    return resp.status_code == 201


# ---------------------------------------------------------------------------
# Process one entry
# ---------------------------------------------------------------------------

def process_entry(entry, headers, slug_overrides, dry_run=False):
    title = entry["title"]
    media_type = entry["media_type"]
    month, year = entry["month"], entry["year"]
    seasons = entry["seasons"]
    episodes = entry["episodes"]
    year_hint = entry["year_hint"]
    note = entry["note"]
    watched_at = _build_watched_at(month, year)

    # Print status line
    label = media_type if media_type != "auto" else "auto"
    parts = [f"[{year}-{month:02d}] {title} ({label})"]
    if seasons:
        parts.append(f"S{seasons}")
    if episodes:
        parts.append(f"E{episodes}")
    if year_hint:
        parts.append(f"({year_hint})")
    if note:
        parts.append(f"[{note}]")
    print("\n" + " ".join(parts))

    # Search
    search_type = "show" if media_type in ("show-season", "show-episodes") else media_type
    result, matched_type = search_trakt(title, search_type, headers, slug_overrides, year_hint)

    if not result:
        print(f"  *** NOT FOUND on Trakt — skipping ***")
        return False

    trakt_id = result.get("ids", {}).get("trakt")
    found_title = result.get("title", title)
    found_year = result.get("year", "")
    print(f"  Found: {found_title} ({found_year}) [{matched_type}, trakt:{trakt_id}]")

    if dry_run:
        print(f"  [DRY RUN] Would sync to history")
        return True

    # Movie
    if matched_type == "movie":
        return _sync_history(
            {"movies": [{"ids": result["ids"], "watched_at": watched_at}]}, headers
        )

    # Show — entire
    if media_type in ("auto", "show") and not seasons and not episodes:
        return _sync_history(
            {"shows": [{"ids": result["ids"], "watched_at": watched_at}]}, headers
        )

    # Show — specific seasons
    if seasons and not episodes:
        season_objs = []
        for s in seasons:
            eps = _get_season_episodes(trakt_id, s, headers)
            if eps:
                season_objs.append({
                    "number": s,
                    "episodes": [{"number": n, "watched_at": watched_at} for (_, n) in eps],
                })
            else:
                season_objs.append({"number": s, "watched_at": watched_at})
        return _sync_history(
            {"shows": [{"ids": result["ids"], "seasons": season_objs}]}, headers
        )

    # Show — specific episodes
    if episodes:
        season_num = seasons[0] if seasons else 1
        ep_objs = [{"number": ep, "watched_at": watched_at} for ep in episodes]
        return _sync_history(
            {"shows": [{"ids": result["ids"], "seasons": [{"number": season_num, "episodes": ep_objs}]}]},
            headers,
        )

    return False


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="Import a plain-text watch list into Trakt.tv",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Watchlist format:\n"
            "  Month headers like 'January 2024', then one title per line.\n"
            "  Optional: ', Season 1-3', ', Episodes 1-5', '(2022)', '[movie]'\n"
            "\n"
            "Examples:\n"
            "  python3 trakt_import.py watchlist.txt --dry-run\n"
            "  python3 trakt_import.py watchlist.txt\n"
            "\n"
            "See the docstring at the top of this script for full documentation."
        ),
    )
    parser.add_argument("watchlist", help="Path to watchlist text file")
    parser.add_argument("--dry-run", action="store_true", help="Preview matches without syncing")
    args = parser.parse_args()

    if args.dry_run:
        print("*** DRY RUN MODE — no changes will be made to Trakt ***\n")

    # Credentials
    client_id, client_secret = load_credentials()

    # Parse input
    if not os.path.isfile(args.watchlist):
        print(f"Error: file not found: {args.watchlist}")
        sys.exit(1)

    entries = parse_watchlist(args.watchlist)
    if not entries:
        print("No entries found. Check the file format (need month headers like 'January 2024').")
        sys.exit(1)

    print(f"Parsed {len(entries)} entries from {args.watchlist}")

    # Slug overrides
    slug_overrides = load_slug_overrides()
    if slug_overrides:
        print(f"Loaded {len(slug_overrides)} slug overrides from slug_overrides.txt")

    # Auth
    access_token = authenticate(client_id, client_secret)
    headers = get_headers(client_id, access_token)

    resp = requests.get(f"{TRAKT_BASE}/users/me", headers=headers)
    if resp.status_code == 200:
        print(f"Logged in as: {resp.json().get('username', 'unknown')}")
    else:
        print("Warning: Could not verify user identity")

    # Process
    print(f"\nProcessing {len(entries)} entries...")
    print("=" * 60)

    success, failed, skipped = 0, 0, []

    for entry in entries:
        try:
            if process_entry(entry, headers, slug_overrides, dry_run=args.dry_run):
                success += 1
            else:
                failed += 1
                skipped.append(entry["title"])
        except Exception as e:
            print(f"  *** Error: {e} ***")
            failed += 1
            skipped.append(entry["title"])

    print("\n" + "=" * 60)
    label = "matched" if args.dry_run else "succeeded"
    print(f"DONE! {success} {label}, {failed} failed/skipped")
    if skipped:
        print(f"\nFailed/skipped titles (may need manual add):")
        for t in skipped:
            print(f"  - {t}")


if __name__ == "__main__":
    main()
