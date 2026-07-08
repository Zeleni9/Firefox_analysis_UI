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

INSIGHTS_QUERY = """
    SELECT u.url, u.title, COUNT(*) AS visits
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE u.url LIKE 'http%'
      {date_filter}
    GROUP BY u.id
    ORDER BY visits DESC
"""

INSIGHTS_STATS_QUERY = """
    SELECT
        COUNT(*) AS total_visits,
        COUNT(DISTINCT date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime')) AS active_days,
        MIN(date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime')) AS first_day,
        MAX(date((v.visit_time / 1000000) - 11644473600, 'unixepoch', 'localtime')) AS last_day
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE u.url LIKE 'http%'
      {date_filter}
"""

DOMAIN_URLS_QUERY = """
    SELECT u.url, u.title, COUNT(*) AS visits
    FROM visits v
    JOIN urls u ON v.url = u.id
    WHERE u.url LIKE 'http%'
      {date_filter}
      AND (
        u.url = :http_exact OR u.url = :https_exact OR
        u.url = :http_www_exact OR u.url = :https_www_exact OR
        u.url LIKE :http_path OR u.url LIKE :https_path OR
        u.url LIKE :http_www_path OR u.url LIKE :https_www_path OR
        u.url LIKE :http_query OR u.url LIKE :https_query OR
        u.url LIKE :http_www_query OR u.url LIKE :https_www_query OR
        u.url LIKE :http_hash OR u.url LIKE :https_hash OR
        u.url LIKE :http_www_hash OR u.url LIKE :https_www_hash
      )
    GROUP BY u.id
    ORDER BY visits DESC
    LIMIT :limit
"""

def open_db():
    uri = "file:" + DB_PATH.replace("?", "%3F") + "?mode=ro&immutable=1"
    return sqlite3.connect(uri, uri=True)

def load_takeout_index(path):
    with open(path, "r", encoding="utf-8") as fh:
        payload = json.load(fh)

    entries = payload.get("Browser History", []) if isinstance(payload, dict) else payload
    history = {}
    urls = {}

    for entry in entries:
        if not isinstance(entry, dict):
            continue

        url = entry.get("url") or entry.get("titleUrl") or ""
        if not isinstance(url, str) or not url.startswith("http"):
            continue

        raw_usec = entry.get("time_usec")
        raw_time = entry.get("time")
        if raw_usec is not None:
            try:
                ts = int(raw_usec) / 1_000_000
            except (TypeError, ValueError):
                continue
        elif isinstance(raw_time, str):
            try:
                ts = datetime.fromisoformat(raw_time.replace("Z", "+00:00")).timestamp()
            except ValueError:
                continue
        else:
            continue

        day = datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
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

def date_filter_params(start, end):
    if bool(start) != bool(end):
        raise ValueError("start and end must be provided together")
    if not start:
        return "", {}
    return "AND v.visit_time BETWEEN :start AND :end", {
        "start": iso_to_chrome_us(start),
        "end": iso_to_chrome_us(end, end=True),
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

def in_range(day, start, end):
    return (not start or start <= day) and (not end or day <= end)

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

def takeout_insights(start, end, limit):
    domain_totals = {}
    url_totals = {}
    active_days = 0
    first_day = None
    last_day = None
    total_visits = 0

    for day, sites in TAKEOUT_INDEX["history"].items():
        if not in_range(day, start, end):
            continue
        if sites:
            active_days += 1
            first_day = day if first_day is None or day < first_day else first_day
            last_day = day if last_day is None or day > last_day else last_day
        for domain, visits in sites.items():
            domain_totals[domain] = domain_totals.get(domain, 0) + visits
            total_visits += visits

    for (day, domain), url_rows in TAKEOUT_INDEX["urls"].items():
        if not in_range(day, start, end):
            continue
        for url, info in url_rows.items():
            if url not in url_totals:
                url_totals[url] = {
                    "url": info["url"],
                    "title": info["title"],
                    "domain": domain,
                    "visits": 0,
                }
            url_totals[url]["visits"] += info["visits"]

    top_domains = sorted(domain_totals.items(), key=lambda x: (-x[1], x[0]))[:limit]
    top_urls = sorted(url_totals.values(), key=lambda x: (-x["visits"], x["url"]))[:limit]

    return {
        "summary": {
            "total_visits": total_visits,
            "active_days": active_days,
            "first_day": first_day,
            "last_day": last_day,
            "domain_count": len(domain_totals),
        },
        "domains": [
            {
                "domain": domain,
                "visits": visits,
                "share": (visits / total_visits * 100) if total_visits else 0,
            }
            for domain, visits in top_domains
        ],
        "urls": [
            {
                **item,
                "share": (item["visits"] / total_visits * 100) if total_visits else 0,
            }
            for item in top_urls
        ],
    }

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

@app.route("/api/insights")
def api_insights():
    start, end = request.args.get("start", ""), request.args.get("end", "")
    limit = min(max(request.args.get("limit", default=50, type=int), 1), 200)

    if bool(start) != bool(end):
        return jsonify({"error": "start and end must be provided together"}), 400

    if USE_TAKEOUT_JSON:
        return jsonify(takeout_insights(start, end, limit))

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

    if USE_TAKEOUT_JSON:
        rows = []
        for (day, row_domain), url_rows in TAKEOUT_INDEX["urls"].items():
            if row_domain != domain or not in_range(day, start, end):
                continue
            rows.extend(url_rows.values())

        merged = {}
        for row in rows:
            url = row["url"]
            if url not in merged:
                merged[url] = {
                    "url": row["url"],
                    "title": row["title"],
                    "domain": domain,
                    "visits": 0,
                }
            merged[url]["visits"] += row["visits"]
        return jsonify(sorted(merged.values(), key=lambda x: (-x["visits"], x["url"]))[:limit])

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
