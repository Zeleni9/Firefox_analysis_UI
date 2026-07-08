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

INSIGHTS_QUERY = """
    SELECT p.url, p.title, COUNT(*) AS visits
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE p.url LIKE 'http%'
      {date_filter}
    GROUP BY p.id
    ORDER BY visits DESC
"""

INSIGHTS_STATS_QUERY = """
    SELECT
        COUNT(*) AS total_visits,
        COUNT(DISTINCT date(h.visit_date / 1000000, 'unixepoch', 'localtime')) AS active_days,
        MIN(date(h.visit_date / 1000000, 'unixepoch', 'localtime')) AS first_day,
        MAX(date(h.visit_date / 1000000, 'unixepoch', 'localtime')) AS last_day
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE p.url LIKE 'http%'
      {date_filter}
"""

DOMAIN_URLS_QUERY = """
    SELECT p.url, p.title, COUNT(*) AS visits
    FROM moz_historyvisits h
    JOIN moz_places p ON h.place_id = p.id
    WHERE p.url LIKE 'http%'
      {date_filter}
      AND (
        p.url = :http_exact OR p.url = :https_exact OR
        p.url = :http_www_exact OR p.url = :https_www_exact OR
        p.url LIKE :http_path OR p.url LIKE :https_path OR
        p.url LIKE :http_www_path OR p.url LIKE :https_www_path OR
        p.url LIKE :http_query OR p.url LIKE :https_query OR
        p.url LIKE :http_www_query OR p.url LIKE :https_www_query OR
        p.url LIKE :http_hash OR p.url LIKE :https_hash OR
        p.url LIKE :http_www_hash OR p.url LIKE :https_www_hash
      )
    GROUP BY p.id
    ORDER BY visits DESC
    LIMIT :limit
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

def date_filter_params(start, end):
    if bool(start) != bool(end):
        raise ValueError("start and end must be provided together")
    if not start:
        return "", {}
    return "AND h.visit_date BETWEEN :start AND :end", {
        "start": iso_to_us(start),
        "end": iso_to_us(end, end=True),
    }

def domain_match_params(domain):
    return {
        "http_exact": f"http://{domain}",
        "https_exact": f"https://{domain}",
        "http_www_exact": f"http://www.{domain}",
        "https_www_exact": f"https://www.{domain}",
        "http_path": f"http://{domain}/%",
        "https_path": f"https://{domain}/%",
        "http_www_path": f"http://www.{domain}/%",
        "https_www_path": f"https://www.{domain}/%",
        "http_query": f"http://{domain}?%",
        "https_query": f"https://{domain}?%",
        "http_www_query": f"http://www.{domain}?%",
        "https_www_query": f"https://www.{domain}?%",
        "http_hash": f"http://{domain}#%",
        "https_hash": f"https://{domain}#%",
        "http_www_hash": f"http://www.{domain}#%",
        "https_www_hash": f"https://www.{domain}#%",
    }

def format_insights(rows, stats, limit):
    total = stats["total_visits"] or 0
    domains = {}
    top_urls = []

    for row in rows:
        visits = row["visits"]
        domain = extract_domain(row["url"])
        domains[domain] = domains.get(domain, 0) + visits
        if len(top_urls) < limit:
            top_urls.append({
                "url": row["url"],
                "title": row["title"] or row["url"],
                "domain": domain,
                "visits": visits,
                "share": (visits / total * 100) if total else 0,
            })

    top_domains = sorted(domains.items(), key=lambda x: (-x[1], x[0]))[:limit]
    return {
        "summary": {
            "total_visits": total,
            "active_days": stats["active_days"] or 0,
            "first_day": stats["first_day"],
            "last_day": stats["last_day"],
            "domain_count": len(domains),
        },
        "domains": [
            {
                "domain": domain,
                "visits": visits,
                "share": (visits / total * 100) if total else 0,
            }
            for domain, visits in top_domains
        ],
        "urls": top_urls,
    }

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

@app.route("/api/insights")
def api_insights():
    start, end = request.args.get("start", ""), request.args.get("end", "")
    limit = min(max(request.args.get("limit", default=50, type=int), 1), 200)
    if bool(start) != bool(end):
        return jsonify({"error": "start and end must be provided together"}), 400
    try:
        date_filter, params = date_filter_params(start, end)
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(INSIGHTS_QUERY.format(date_filter=date_filter), params).fetchall()
        stats = conn.execute(INSIGHTS_STATS_QUERY.format(date_filter=date_filter), params).fetchone()
        conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify(format_insights(rows, stats, limit))

@app.route("/api/domain-urls")
def api_domain_urls():
    domain = request.args.get("domain", "").strip()
    start, end = request.args.get("start", ""), request.args.get("end", "")
    limit = min(max(request.args.get("limit", default=100, type=int), 1), 500)
    if not domain:
        return jsonify({"error": "domain required"}), 400
    if bool(start) != bool(end):
        return jsonify({"error": "start and end must be provided together"}), 400
    try:
        date_filter, params = date_filter_params(start, end)
        params.update(domain_match_params(domain))
        params["limit"] = limit
        conn = open_db()
        conn.row_factory = sqlite3.Row
        rows = conn.execute(DOMAIN_URLS_QUERY.format(date_filter=date_filter), params).fetchall()
        conn.close()
    except Exception as e:
        return jsonify({"error": str(e)}), 500

    return jsonify([
        {
            "url": row["url"],
            "title": row["title"] or row["url"],
            "domain": extract_domain(row["url"]),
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
