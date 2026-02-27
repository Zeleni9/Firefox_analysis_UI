#!/usr/bin/env python3
"""Chrome history visualizer — kanban UI served from Chrome's History sqlite"""

import re
import os
import sys
import json
import sqlite3
import argparse
from datetime import datetime
from flask import Flask, jsonify, request, render_template

app = Flask(__name__)
DB_PATH = None
USE_TAKEOUT_JSON = False
TAKEOUT_INDEX = None

# Chrome timestamps are microseconds since 1601-01-01 (Windows FILETIME)
# Unix epoch starts 1970-01-01, which is 11644473600 seconds after 1601-01-01
CHROME_EPOCH_OFFSET = 11_644_473_600

HISTORY_QUERY = """
    SELECT
        u.url,
        date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime') AS day,
        COUNT(*) AS visits
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE u.url LIKE 'http%'
      AND v.visit_time BETWEEN :start AND :end
    GROUP BY day, u.id
    ORDER BY day, visits DESC
"""

URL_QUERY = """
    SELECT u.url, u.title, COUNT(*) AS visits
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime') = :day
      AND (u.url LIKE :p1 OR u.url LIKE :p2 OR u.url LIKE :p3 OR u.url LIKE :p4)
    GROUP BY u.id
    ORDER BY visits DESC
"""

SEARCH_QUERY = """
    SELECT u.url, u.title,
           date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime') AS day,
           COUNT(*) AS visits
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE u.url LIKE 'http%'
      AND (u.url LIKE :q OR u.title LIKE :q)
    GROUP BY u.id
    ORDER BY visits DESC
    LIMIT 200
"""

def open_db():
    uri = "file:" + DB_PATH.replace("?", "%3F") + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)

def load_takeout_index(path):
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    entries = payload.get("Browser History", []) if isinstance(payload, dict) else []
    history = {}
    urls = {}

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        url = entry.get("url", "")
        if not isinstance(url, str) or not url.startswith("http"):
            continue

        raw_usec = entry.get("time_usec")
        if raw_usec is None:
            continue

        try:
            ts_usec = int(raw_usec)
        except (TypeError, ValueError):
            continue

        day = datetime.fromtimestamp(ts_usec / 1_000_000).strftime("%Y-%m-%d")
        domain = extract_domain(url)

        history.setdefault(day, {})
        history[day][domain] = history[day].get(domain, 0) + 1

        url_key = (day, domain)
        urls.setdefault(url_key, {})
        url_rows = urls[url_key]
        if url not in url_rows:
            title = entry.get("title")
            url_rows[url] = {
                "url": url,
                "title": title if isinstance(title, str) and title else url,
                "visits": 0,
            }
        url_rows[url]["visits"] += 1

    return {"history": history, "urls": urls}

def iso_to_chrome_us(iso, end=False):
    suffix = " 23:59:59" if end else " 00:00:00"
    unix_ts = datetime.strptime(iso + suffix, "%Y-%m-%d %H:%M:%S").timestamp()
    return int((unix_ts + CHROME_EPOCH_OFFSET) * 1_000_000)

def extract_domain(url):
    m = re.match(r"^https?://(?:www\.)?([^/?#]+)", url)
    return m.group(1) if m else url

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/api/history")
def api_history():
    start, end = request.args.get("start", ""), request.args.get("end", "")
    if not start or not end:
        return jsonify({"error": "start and end required"}), 400

    if USE_TAKEOUT_JSON:
        days = {}
        for day, sites in TAKEOUT_INDEX["history"].items():
            if start <= day <= end:
                days[day] = sorted(
                    [{"domain": d, "visits": v} for d, v in sites.items()],
                    key=lambda x: -x["visits"],
                )[:20]
        return jsonify(days)

    try:
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(HISTORY_QUERY, {
            "start": iso_to_chrome_us(start),
            "end": iso_to_chrome_us(end, end=True),
        }).fetchall()
        conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    days = {}
    for row in rows:
        d = row["day"]
        dom = extract_domain(row["url"])
        days.setdefault(d, {})
        days[d][dom] = days[d].get(dom, 0) + row["visits"]

    return jsonify({
        day: sorted([{"domain": d, "visits": v} for d, v in sites.items()], key=lambda x: -x["visits"])[:20]
        for day, sites in days.items()
    })

@app.route("/api/urls")
def api_urls():
    day = request.args.get("day", "")
    dom = request.args.get("domain", "")
    if not day or not dom:
        return jsonify({"error": "day and domain required"}), 400

    if USE_TAKEOUT_JSON:
        url_rows = TAKEOUT_INDEX["urls"].get((day, dom), {}).values()
        return jsonify(sorted(url_rows, key=lambda x: -x["visits"]))

    try:
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(URL_QUERY, {
            "day": day,
            "p1": f"http://{dom}/%",
            "p2": f"https://{dom}/%",
            "p3": f"http://www.{dom}/%",
            "p4": f"https://www.{dom}/%",
        }).fetchall()
        conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify([
        {"url": row["url"], "title": row["title"] or row["url"], "visits": row["visits"]}
        for row in rows
    ])

@app.route("/api/search")
def api_search():
    q = request.args.get("q", "").strip()
    if not q:
        return jsonify([])

    if USE_TAKEOUT_JSON:
        ql = q.lower()
        seen = {}  # url -> aggregated result
        for (day, domain), url_rows in TAKEOUT_INDEX["urls"].items():
            for url, info in url_rows.items():
                if ql in url.lower() or ql in info["title"].lower():
                    if url not in seen:
                        seen[url] = {
                            "url": info["url"],
                            "title": info["title"],
                            "domain": domain,
                            "day": day,
                            "visits": info["visits"],
                        }
                    else:
                        seen[url]["visits"] += info["visits"]
                        if day > seen[url]["day"]:
                            seen[url]["day"] = day
        return jsonify(sorted(seen.values(), key=lambda x: -x["visits"])[:200])

    try:
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(SEARCH_QUERY, {"q": f"%{q}%"}).fetchall()
        conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify([
        {
            "url": row["url"],
            "title": row["title"] or row["url"],
            "domain": extract_domain(row["url"]),
            "day": row["day"],
            "visits": row["visits"],
        }
        for row in rows
    ])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Chrome history visualizer")
    parser.add_argument("-f", "--file", required=True, metavar="PATH",
                        help="Path to Chrome's History sqlite file or Google Takeout History.json")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print(f"Error: file not found: {args.file}")
        sys.exit(1)

    DB_PATH = os.path.abspath(args.file)

    if DB_PATH.lower().endswith(".json"):
        try:
            TAKEOUT_INDEX = load_takeout_index(DB_PATH)
            USE_TAKEOUT_JSON = True
        except Exception as e:
            print(f"Error: could not parse Takeout JSON: {e}")
            sys.exit(1)

    print(f"\n  Open http://localhost:{args.port} in your browser\n")
    app.run(port=args.port, debug=False)
