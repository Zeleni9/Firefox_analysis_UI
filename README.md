# Firefox User-Data Analysis

Tools for analysing your Firefox browsing history and bookmarks directly from the `places.sqlite` database — no extensions, no cloud, fully local.

## Tools

### `visualize.py` — Interactive history browser

A local web UI that lets you explore your browsing history as a kanban-style board, grouped by day.

**Week view** — 7 columns, one per day, with visited domains and visit counts:

![Week view](imgs/week_view_01.png)

Click any domain to expand and see every individual URL visited that day:

![Expanded URL list](imgs/week_view_00.png)

**Month view** — calendar grid showing top sites per day with total visit counts:

![Month view](imgs/month_view.png)

**Features:**

- Week and month views
- Navigate week by week or jump an entire year with `« yr` / `yr »`
- Click any domain to expand/collapse its individual URLs
- Visit counts per domain and per URL
- Favicons for quick recognition
- Today highlighted in orange

**Usage:**

```bash
pip install flask
python visualize.py -f /path/to/places.sqlite
# Open http://localhost:5000
```

---

### `analyze_history.py` — Top sites by visit count (CSV)

Aggregates all visits by domain and prints a sorted CSV.

```bash
python analyze_history.py -f /path/to/places.sqlite
```

Output:

```text
host;visit_count
google.com;1847
youtube.com;932
github.com;541
...
```

---

### `analyze_bookmarks.py` — Bookmarks export (CSV)

Exports all bookmarks with title, URL, and date added.

```bash
python analyze_bookmarks.py -f /path/to/places.sqlite
```

Output:

```text
title;url;date_added_unix
My Bookmark;https://example.com;1700000000
...
```

---

## Finding your places.sqlite

| OS      | Default path                                                                  |
| ------- | ----------------------------------------------------------------------------- |
| macOS   | `~/Library/Application Support/Firefox/Profiles/*.default*/places.sqlite`     |
| Linux   | `~/.mozilla/firefox/*.default*/places.sqlite`                                 |
| Windows | `%APPDATA%\Mozilla\Firefox\Profiles\*.default*\places.sqlite`                 |

> **Tip:** Close Firefox before running any tool, or copy the file first — Firefox locks the database while running.

## License

Licensed under GPL v3. Contributions are automatically licensed under GPL v3 as well.
