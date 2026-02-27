import sqlite3
import re
import sys
import os
import argparse

def open_db(path):
    if not os.path.isfile(path):
        print(f"Error: file not found: {path}")
        sys.exit(1)
    return sqlite3.connect(f"file:{path}?immutable=1", uri=True)

def analyze_history(conn):
    places = conn.execute(
        "SELECT url, visit_count FROM moz_places ORDER BY visit_count DESC, url ASC"
    ).fetchall()

    visit_count_for_host = {}
    for url, count in places:
        if not url.startswith("http"):
            continue
        host = re.sub(r"^https?://([^/]+).*$", r"\1", url)
        if host.startswith("www."):
            host = host[4:]
        visit_count_for_host[host] = visit_count_for_host.get(host, 0) + count

    sorted_hosts = sorted(visit_count_for_host.items(), key=lambda x: -x[1])
    print("host;visit_count")
    for host, count in sorted_hosts:
        print(f"{host};{count}")

def main():
    parser = argparse.ArgumentParser(
        description="Analyze Firefox history from places.sqlite."
    )
    parser.add_argument("-f", "--file", required=True, metavar="PATH",
                        help="Path to Firefox profile's places.sqlite")
    args = parser.parse_args()

    conn = open_db(args.file)
    analyze_history(conn)
    conn.close()

if __name__ == "__main__":
    main()
