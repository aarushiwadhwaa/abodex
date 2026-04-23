"""
data.py
-------
Handles all the data for AbodeX.

What this file does, in plain English:
  1. Asks the Nestoria API for real apartment listings in the city the
     student typed. Nestoria is a free public housing search engine
     that covers many countries (UK, Germany, Spain, France, Italy,
     Australia, India, etc.). It does not need an API key.
  2. If the API is down or rate-limits us, we fall back to a small
     bundled CSV file (mock_listings.csv) so the app still works.
  3. Saves everything (listings, user preferences, chat messages) into
     a local SQLite database file called "abodex.db", so we don't lose
     it between runs.

More info on Nestoria's API: https://www.nestoria.com/help/api-tech
"""

import json
import os
import sqlite3
import time
from datetime import datetime

import pandas as pd
import requests


# ===============================================================
# File paths and constants
# ===============================================================

# Folder where THIS file lives. We put the database and CSV next to it
# so paths work no matter where the app is launched from.
FOLDER = os.path.dirname(__file__)

# Path to the SQLite database file (auto-created on first run).
DB_FILE = os.path.join(FOLDER, "abodex.db")

# Path to the mock CSV, used as a backup if the API is unreachable.
MOCK_CSV = os.path.join(FOLDER, "mock_listings.csv")

# Nestoria has a different API URL for each country. We map common
# exchange-student cities to the matching country suffix.
# (If the student types a city we don't recognise, we default to the UK.)
CITY_TO_COUNTRY = {
    # Germany
    "berlin": "de", "munich": "de", "hamburg": "de", "cologne": "de",
    "frankfurt": "de", "heidelberg": "de", "bonn": "de",
    # Spain
    "madrid": "es", "barcelona": "es", "valencia": "es", "seville": "es",
    # France
    "paris": "fr", "lyon": "fr", "marseille": "fr", "toulouse": "fr",
    # Italy
    "rome": "it", "milan": "it", "bologna": "it", "florence": "it",
    # UK
    "london": "co.uk", "oxford": "co.uk", "cambridge": "co.uk",
    "manchester": "co.uk", "edinburgh": "co.uk",
    # Australia
    "sydney": "com.au", "melbourne": "com.au", "brisbane": "com.au",
    # India
    "delhi": "in", "mumbai": "in", "bangalore": "in",
}

# Each country has a main currency. We store this alongside the price
# so the UI can show "€900" instead of just "900".
COUNTRY_TO_CURRENCY = {
    "de": "EUR", "es": "EUR", "fr": "EUR", "it": "EUR",
    "co.uk": "GBP", "com.au": "AUD", "in": "INR",
}

# We only re-fetch from the API if the cached data is older than this
# many seconds (1 hour). Keeps the app snappy and avoids rate-limits.
CACHE_SECONDS = 60 * 60

# Backup list of universities per city — used if OpenStreetMap's
# amenity API is down. Keeps the map meaningful even when offline.
FALLBACK_UNIVERSITIES = {
    "Berlin": [("Humboldt University", 52.5192, 13.3936),
               ("TU Berlin", 52.5125, 13.3269)],
    "Madrid": [("Complutense University", 40.4469, -3.7281)],
    "Barcelona": [("University of Barcelona", 41.3869, 2.1647)],
    "Paris": [("Sorbonne University", 48.8471, 2.3445)],
    "London": [("University College London", 51.5246, -0.1340),
               ("Imperial College London", 51.4988, -0.1749)],
    "Milan": [("Politecnico di Milano", 45.4785, 9.2272)],
    "Rome": [("Sapienza University", 41.9010, 12.5165)],
    "Sydney": [("University of Sydney", -33.8886, 151.1873)],
}


# ===============================================================
# Database setup
# ===============================================================

def get_connection():
    """Open a connection to our SQLite database.

    Returns:
        A sqlite3 connection object ready to run queries on.
    """
    # check_same_thread=False lets Streamlit (which uses multiple threads
    # behind the scenes) share this connection without errors.
    conn = sqlite3.connect(DB_FILE, check_same_thread=False)
    # This makes rows act like dicts — so we can write row["city"]
    # instead of row[1], which is much more readable.
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    """Create the three database tables if they don't exist yet.

    Safe to call every time the app starts — "IF NOT EXISTS" means
    SQLite skips the CREATE if the table is already there.
    """
    conn = get_connection()
    cur = conn.cursor()

    # -------- Table 1: listings (cached apartment data) --------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS listings (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            city TEXT,
            price REAL,
            currency TEXT,
            size_m2 REAL,
            furnished INTEGER,
            private_bathroom INTEGER,
            lift INTEGER,
            flatmates_count INTEGER,
            flatmates_gender TEXT,
            latitude REAL,
            longitude REAL,
            available_from TEXT,
            available_to TEXT,
            listing_url TEXT,
            contact_id TEXT,
            fetched_at REAL
        )
    """)

    # -------- Table 2: preferences (one row per user) --------
    # We store the whole preference form as JSON to keep things simple
    # — that way we don't need to change the schema every time we add
    # a new slider.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS preferences (
            user_email TEXT PRIMARY KEY,
            payload TEXT,
            updated_at REAL
        )
    """)

    # -------- Table 3: messages (chat history) --------
    cur.execute("""
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            listing_id INTEGER,
            sender TEXT,
            receiver TEXT,
            message TEXT,
            timestamp TEXT
        )
    """)

    conn.commit()
    conn.close()


# ===============================================================
# Nestoria API — fetching real listings
# ===============================================================

def nestoria_url(city):
    """Return the right Nestoria API URL for this city's country.

    Example: "Berlin" -> "https://api.nestoria.de/api"
    """
    # .lower() so "BERLIN", "Berlin", and "berlin" all match.
    country = CITY_TO_COUNTRY.get(city.lower(), "co.uk")  # default UK
    return "https://api.nestoria." + country + "/api"


def country_currency(city):
    """Return the currency code for this city (e.g. 'EUR', 'GBP')."""
    country = CITY_TO_COUNTRY.get(city.lower(), "co.uk")
    return COUNTRY_TO_CURRENCY.get(country, "GBP")


def parse_nestoria_listing(item, city):
    """Convert one listing from Nestoria's JSON into our own format.

    Nestoria doesn't give us every field we want (e.g. flatmates,
    exact availability dates). We do our best to derive what we can
    from the listing's "keywords" text, and use neutral defaults for
    the rest. This keeps the code simple and honest.

    Returns None if the listing is missing essentials (like coordinates).
    """
    # Without coordinates we can't plot the listing on the map, so skip.
    lat = item.get("latitude")
    lon = item.get("longitude")
    if lat is None or lon is None:
        return None

    # "keywords" is a comma-separated string like "furnished, balcony, lift"
    # We search it for the features we care about.
    keywords = (item.get("keywords") or "").lower()
    is_furnished = "furnished" in keywords
    has_lift = ("elevator" in keywords) or ("lift" in keywords)

    # If the listing reports at least one bathroom, assume it's private.
    # (Nestoria doesn't have a dedicated "private bathroom" flag.)
    bathroom_count = item.get("bathroom_number") or 0
    has_private_bathroom = int(bathroom_count) >= 1

    # Nestoria's price is in local currency (EUR, GBP, AUD...)
    # We store both the number and the currency code.
    price = float(item.get("price") or 0)
    currency = item.get("price_currency") or country_currency(city)

    # Build a single row matching our listings table schema.
    row = {
        "title": item.get("title") or "Listing",
        "city": city.title(),  # "berlin" -> "Berlin"
        "price": price,
        "currency": currency,
        "size_m2": float(item.get("size") or 0),
        "furnished": 1 if is_furnished else 0,
        "private_bathroom": 1 if has_private_bathroom else 0,
        "lift": 1 if has_lift else 0,
        # Nestoria doesn't expose flatmate info, so use neutral defaults.
        "flatmates_count": 0,
        "flatmates_gender": "any",
        "latitude": float(lat),
        "longitude": float(lon),
        # Nestoria doesn't publish exact dates — leave empty.
        "available_from": "",
        "available_to": "",
        "listing_url": item.get("lister_url") or "",
        "contact_id": (item.get("datasource_name") or "landlord"),
    }
    return row


def fetch_from_nestoria(city, max_results=30):
    """Ask the Nestoria API for listings in the given city.

    Returns a list of listing dicts, or an empty list if anything
    goes wrong (no internet, rate-limit, bad response, etc.). The
    caller falls back to the mock CSV in that case.
    """
    url = nestoria_url(city)

    # Parameters are documented at
    # https://www.nestoria.com/help/api-search-listings
    params = {
        "action": "search_listings",       # tells Nestoria what we want
        "encoding": "json",                # get JSON back (not XML)
        "listing_type": "rent",            # rentals (not for-sale)
        "place_name": city,                # the city name the student typed
        "number_of_results": max_results,  # how many listings to return
        "pretty": 1,                       # nicely formatted JSON
    }

    # We use try/except because the network can fail in many ways —
    # no WiFi, DNS issue, timeout, etc. We handle them all the same way.
    try:
        response = requests.get(url, params=params, timeout=8)
    except requests.RequestException:
        return []  # any network error -> fall back to CSV

    # HTTP status 200 means success. Anything else (rate-limit, error)
    # means we should fall back.
    if response.status_code != 200:
        return []

    # Parse the JSON body. If Nestoria returns invalid JSON, give up.
    try:
        data = response.json()
    except ValueError:
        return []

    # Nestoria structures its response as
    #   { "response": { "listings": [ ... ] } }
    raw_listings = data.get("response", {}).get("listings", [])

    # Walk through each raw listing and convert it to our format.
    rows = []
    for item in raw_listings:
        row = parse_nestoria_listing(item, city)
        if row is not None:
            rows.append(row)
    return rows


# ===============================================================
# Fallback: load from the mock CSV
# ===============================================================

def load_mock_listings(city=None):
    """Load listings from the bundled CSV file.

    Used only when the Nestoria API fails or returns nothing.
    If `city` is given, we filter to just that city.
    """
    # pandas reads the CSV into a DataFrame — a table-like object.
    df = pd.read_csv(MOCK_CSV)

    # Optional city filter (case-insensitive).
    if city is not None:
        df = df[df["city"].str.lower() == city.lower()]

    # Our CSV stores True/False as text. Convert to 0/1 for SQLite.
    for column in ["furnished", "private_bathroom", "lift"]:
        df[column] = df[column].astype(str).str.lower().map({"true": 1, "false": 0})
        df[column] = df[column].fillna(0).astype(int)

    # Return as a list of dicts — the format the rest of the code expects.
    return df.to_dict(orient="records")


# ===============================================================
# Saving + loading listings from SQLite
# ===============================================================

def save_listings_to_db(listings):
    """Save a batch of listings into the SQLite `listings` table.

    We first DELETE any existing rows for the same city so repeat
    searches don't accumulate duplicates.
    """
    if len(listings) == 0:
        return

    conn = get_connection()
    cur = conn.cursor()

    # Find all the cities we're about to save, then clear them first.
    cities_to_clear = set()
    for row in listings:
        cities_to_clear.add(row["city"])
    for city in cities_to_clear:
        cur.execute("DELETE FROM listings WHERE city = ?", (city,))

    # Insert each listing.
    now = time.time()
    for row in listings:
        cur.execute("""
            INSERT INTO listings (
                title, city, price, currency, size_m2,
                furnished, private_bathroom, lift,
                flatmates_count, flatmates_gender,
                latitude, longitude,
                available_from, available_to,
                listing_url, contact_id, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (
            row.get("title"),
            row.get("city"),
            row.get("price"),
            row.get("currency") or "EUR",
            row.get("size_m2"),
            int(bool(row.get("furnished"))),
            int(bool(row.get("private_bathroom"))),
            int(bool(row.get("lift"))),
            row.get("flatmates_count") or 0,
            row.get("flatmates_gender") or "any",
            row.get("latitude"),
            row.get("longitude"),
            row.get("available_from") or "",
            row.get("available_to") or "",
            row.get("listing_url") or "",
            row.get("contact_id") or "landlord",
            now,
        ))

    conn.commit()
    conn.close()


def load_cached_listings(city):
    """Return cached listings for `city` — but only if they're still fresh.

    "Fresh" means fetched within the last CACHE_SECONDS (1 hour).
    """
    conn = get_connection()
    cur = conn.cursor()

    # Anything older than this timestamp counts as stale.
    cutoff = time.time() - CACHE_SECONDS

    cur.execute(
        "SELECT * FROM listings WHERE lower(city) = lower(?) AND fetched_at >= ?",
        (city, cutoff),
    )

    rows = []
    for row in cur.fetchall():
        rows.append(dict(row))  # convert sqlite3.Row to a plain dict

    conn.close()
    return rows


def get_listings(city, force_refresh=False):
    """Main function the app calls to get listings for a city.

    The logic goes:
      1. If we already have fresh cached data, return that (fast).
      2. Otherwise call the Nestoria API.
      3. If that returns nothing, load from the mock CSV.
      4. Save whatever we got to the cache so next time is fast.
    """
    # Step 1: check the cache, unless we were told to force a refresh.
    if not force_refresh:
        cached = load_cached_listings(city)
        if len(cached) > 0:
            return cached

    # Step 2: try the Nestoria API.
    listings = fetch_from_nestoria(city)

    # Step 3: fall back to the CSV if the API gave us nothing.
    if len(listings) == 0:
        listings = load_mock_listings(city=city)

    # Last-resort fallback: if the CSV also has nothing for this city,
    # show all mock listings so the app isn't empty.
    if len(listings) == 0:
        listings = load_mock_listings(city=None)

    # Step 4: persist to SQLite so we have IDs and faster re-loads.
    save_listings_to_db(listings)

    # Re-read from the DB so every listing has its autoincrement `id`
    # (the rest of the app uses this id to track chats, recommendations).
    from_db = load_cached_listings(city)
    if len(from_db) > 0:
        return from_db
    return listings


# ===============================================================
# Preferences — save/load the last sidebar form
# ===============================================================

def save_preferences(user_email, payload):
    """Save the user's latest sidebar preferences as JSON in SQLite."""
    conn = get_connection()
    cur = conn.cursor()

    # "ON CONFLICT DO UPDATE" means: if a row for this user already
    # exists, update it; otherwise insert a new row. One-line upsert.
    cur.execute("""
        INSERT INTO preferences (user_email, payload, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(user_email) DO UPDATE SET
            payload = excluded.payload,
            updated_at = excluded.updated_at
    """, (user_email, json.dumps(payload), time.time()))

    conn.commit()
    conn.close()


def load_preferences(user_email):
    """Return the last saved preferences for a user, or None if none exist."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("SELECT payload FROM preferences WHERE user_email = ?", (user_email,))
    row = cur.fetchone()
    conn.close()

    if row is None:
        return None
    # We stored the payload as a JSON string — parse it back into a dict.
    return json.loads(row["payload"])


# ===============================================================
# Messages — save/load chat history
# ===============================================================

def insert_message(listing_id, sender, receiver, message):
    """Insert one chat message into the messages table."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO messages (listing_id, sender, receiver, message, timestamp)
        VALUES (?, ?, ?, ?, ?)
    """, (
        listing_id, sender, receiver, message,
        datetime.utcnow().isoformat(timespec="seconds"),
    ))
    conn.commit()
    conn.close()


def fetch_messages(listing_id, user_email):
    """Return every message in this listing's chat thread, oldest first."""
    conn = get_connection()
    cur = conn.cursor()
    cur.execute("""
        SELECT * FROM messages
        WHERE listing_id = ? AND (sender = ? OR receiver = ?)
        ORDER BY id ASC
    """, (listing_id, user_email, user_email))

    rows = []
    for row in cur.fetchall():
        rows.append(dict(row))

    conn.close()
    return rows


def fetch_user_conversations(user_email):
    """List every chat thread the user is part of, newest first.

    Returns one row per listing (not one row per message).
    """
    conn = get_connection()
    cur = conn.cursor()

    # This query groups messages by listing_id and picks:
    #   - the most recent timestamp (for sorting)
    #   - the most recent message text (for the inbox preview)
    cur.execute("""
        SELECT m.listing_id, l.title, l.city, l.contact_id,
               MAX(m.timestamp) AS last_ts,
               (SELECT message FROM messages m2
                WHERE m2.listing_id = m.listing_id
                  AND (m2.sender = ? OR m2.receiver = ?)
                ORDER BY m2.id DESC LIMIT 1) AS last_message
        FROM messages m
        LEFT JOIN listings l ON l.id = m.listing_id
        WHERE m.sender = ? OR m.receiver = ?
        GROUP BY m.listing_id
        ORDER BY last_ts DESC
    """, (user_email, user_email, user_email, user_email))

    rows = []
    for row in cur.fetchall():
        rows.append(dict(row))
    conn.close()
    return rows


# ===============================================================
# OpenStreetMap amenities (universities + supermarkets)
# ===============================================================

def fetch_amenities(lat, lon, radius_m=2000):
    """Ask OpenStreetMap for nearby universities and supermarkets.

    Uses the free Overpass API (no key needed). If it fails, we
    return a hardcoded fallback list so the map still has something
    useful on it.
    """
    # This is Overpass Query Language. It reads roughly as:
    # "find every node tagged amenity=university, every node tagged
    #  shop=supermarket, and every way tagged amenity=university,
    #  within `radius_m` meters of (lat, lon)".
    query = (
        "[out:json][timeout:10];"
        "("
        "node[\"amenity\"=\"university\"](around:" + str(radius_m) + "," + str(lat) + "," + str(lon) + ");"
        "node[\"shop\"=\"supermarket\"](around:" + str(radius_m) + "," + str(lat) + "," + str(lon) + ");"
        "way[\"amenity\"=\"university\"](around:" + str(radius_m) + "," + str(lat) + "," + str(lon) + ");"
        ");"
        "out center 40;"
    )

    result = {"university": [], "supermarket": []}

    # Try the API. On failure, use the fallback universities list.
    try:
        response = requests.post(
            "https://overpass-api.de/api/interpreter",
            data={"data": query},
            timeout=8,
        )
    except requests.RequestException:
        # Can't reach the API — fill in fallback universities
        for _, places in FALLBACK_UNIVERSITIES.items():
            for name, u_lat, u_lon in places:
                result["university"].append((name, u_lat, u_lon))
        return result

    if response.status_code != 200:
        return result

    data = response.json()

    # The Overpass response is a list of "elements". Each element is
    # either a node (a single point) or a way (a polygon). For ways,
    # the centre is under "center". We normalise both into (lat, lon).
    for element in data.get("elements", []):
        e_lat = element.get("lat")
        e_lon = element.get("lon")
        if e_lat is None:
            center = element.get("center") or {}
            e_lat = center.get("lat")
            e_lon = center.get("lon")
        if e_lat is None or e_lon is None:
            continue

        tags = element.get("tags", {})
        name = tags.get("name", "Unnamed")

        if tags.get("amenity") == "university":
            result["university"].append((name, e_lat, e_lon))
        elif tags.get("shop") == "supermarket":
            result["supermarket"].append((name, e_lat, e_lon))

    # If the API succeeded but found no universities nearby, still fill
    # in fallbacks so the scoring model has a reference point.
    if len(result["university"]) == 0:
        for _, places in FALLBACK_UNIVERSITIES.items():
            for name, u_lat, u_lon in places:
                result["university"].append((name, u_lat, u_lon))

    return result
