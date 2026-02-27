import sqlite3
import sys
import os
import argparse


def open_db(path):
    if not os.path.isfile(path):
        print(f"Error: file not found: {path}")
        sys.exit(1)
    return sqlite3.connect(f"file:{path}?immutable=1", uri=True)


def analyze_bookmarks(conn):
    rows = conn.execute("""
        SELECT b.title, p.url, b.dateAdded / 1000000
        FROM moz_bookmarks b
        JOIN moz_places p ON b.fk = p.id
        WHERE b.type = 1
          AND p.url LIKE 'http%'
        ORDER BY b.dateAdded DESC
    """).fetchall()

    print("title;url;date_added_unix")
    for title, url, date_added in rows:
        print(f"{(title or '').replace(';', ',')};{url};{date_added}")


def main():
    parser = argparse.ArgumentParser(
        description="Analyze Firefox bookmarks from places.sqlite."
    )
    parser.add_argument("-f", "--file", required=True, metavar="PATH",
                        help="Path to Firefox profile's places.sqlite")
    args = parser.parse_args()

    conn = open_db(args.file)
    analyze_bookmarks(conn)
    conn.close()


if __name__ == "__main__":
    main()