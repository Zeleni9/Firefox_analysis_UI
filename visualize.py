#!/usr/bin/env python3
"""Firefox history visualizer — kanban UI served from places.sqlite"""

import re
import os
import sys
import sqlite3
import argparse
from datetime import datetime
from flask import Flask, jsonify, request, render_template

app = Flask(__name__)
DB_PATH = None

HISTORY_QUERY = """
    SELECT
        p.url,
        date(h.visit_date / 1000000, 'unixepoch', 'localtime') AS day,
        COUNT(*) AS visits
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE p.url LIKE 'http%'
      AND h.visit_date BETWEEN :start AND :end
    GROUP BY day, p.id
    ORDER BY day, visits DESC
"""

URL_QUERY = """
    SELECT p.url, p.title, COUNT(*) AS visits
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE date(h.visit_date / 1000000, 'unixepoch', 'localtime') = :day
      AND (p.url LIKE :p1 OR p.url LIKE :p2 OR p.url LIKE :p3 OR p.url LIKE :p4)
    GROUP BY p.id
    ORDER BY visits DESC
"""

SEARCH_QUERY = """
    SELECT p.url, p.title,
           date(h.visit_date / 1000000, 'unixepoch', 'localtime') AS day,
           COUNT(*) AS visits
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE p.url LIKE 'http%'
      AND (p.url LIKE :q OR p.title LIKE :q)
    GROUP BY p.id
    ORDER BY visits DESC
    LIMIT 200
"""

def open_db():
    uri = "file:" + DB_PATH.replace("?", "%3F") + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)

def iso_to_us(iso, end=False):
    suffix = " 23:59:59" if end else " 00:00:00"
    return int(datetime.strptime(iso + suffix, "%Y-%m-%d %H:%M:%S").timestamp() * 1_000_000)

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
    try:
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(HISTORY_QUERY, {"start": iso_to_us(start), "end": iso_to_us(end, end=True)}).fetchall()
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
    parser = argparse.ArgumentParser(description="Firefox history visualizer")
    parser.add_argument("-f", "--file", required=True, metavar="PATH",
                        help="Path to Firefox profile's places.sqlite")
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()

    if not os.path.isfile(args.file):
        print(f"Error: file not found: {args.file}")
        sys.exit(1)

    DB_PATH = os.path.abspath(args.file)
    print(f"\n  Open http://localhost:{args.port} in your browser\n")
    app.run(port=args.port, debug=False)
