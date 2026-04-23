"""
app.py
------
Main file for AbodeX.

Run with:
    streamlit run app.py

This file builds the web page using Streamlit. It is deliberately kept
thin — the heavy lifting lives in the other three files:
    data.py       — API calls, mock CSV fallback, SQLite database
    model.py      — match-score scoring, similar-listings k-NN
    messaging.py  — chat UI and chat helpers
"""

from datetime import date, timedelta

import folium
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

from data import (
    fetch_amenities,
    get_listings,
    init_db,
    load_preferences,
    save_preferences,
)
from messaging import render_chat, render_inbox
from model import find_similar_listings, rank_listings


# ===============================================================
# Page configuration
# ===============================================================
# Tell Streamlit how to render the browser tab (title, icon, layout).
st.set_page_config(
    page_title="AbodeX — Housing for Exchange Students",
    page_icon="🏠",
    layout="wide",
)

# Create the SQLite tables the first time the app runs.
# (Safe to call every time — it skips tables that already exist.)
init_db()


# ===============================================================
# Session state — short-term memory that survives button clicks
# ===============================================================
# Streamlit re-runs this whole file on every click. `st.session_state`
# is how we keep variables alive across those re-runs.
def setup_session():
    """Create default values for our session-state variables."""
    if "user_email" not in st.session_state:
        st.session_state.user_email = "aarushi.wadhwa@gmail.com"
    if "listings" not in st.session_state:
        st.session_state.listings = []
    if "amenities" not in st.session_state:
        st.session_state.amenities = {"university": [], "supermarket": []}
    if "selected_listing_id" not in st.session_state:
        st.session_state.selected_listing_id = None
    if "viewed_listing_ids" not in st.session_state:
        st.session_state.viewed_listing_ids = []
    if "open_thread_id" not in st.session_state:
        st.session_state.open_thread_id = None


setup_session()


# ===============================================================
# Sidebar — all the preference inputs live here
# ===============================================================

def render_sidebar():
    """Draw the sidebar form and run the search when the user submits."""
    st.sidebar.title("🏠 AbodeX")
    st.sidebar.caption("Find housing for your exchange.")

    # Try to load the user's last saved preferences so the form remembers.
    saved = load_preferences(st.session_state.user_email)
    if saved is None:
        saved = {}
    saved_prefs = saved.get("preferences", {})
    saved_weights = saved.get("weights", {})

    # -------- City + dates --------
    st.sidebar.markdown("### Where & when")
    city = st.sidebar.text_input(
        "City", value=saved_prefs.get("city", "Berlin")
    )

    today = date.today()
    # Default 'from' is today; default 'to' is today + 120 days.
    default_from = saved_prefs.get("from", today.isoformat())
    default_to = saved_prefs.get("to", (today + timedelta(days=120)).isoformat())

    available_from = st.sidebar.date_input("From", value=date.fromisoformat(default_from))
    available_to = st.sidebar.date_input("To", value=date.fromisoformat(default_to))

    # -------- Budget + size --------
    st.sidebar.markdown("### Budget & size")
    budget = st.sidebar.slider(
        "Monthly budget",
        min_value=300, max_value=3000, step=50,
        value=int(saved_prefs.get("budget", 900)),
    )
    size_range = st.sidebar.slider(
        "Room/flat size (m²)",
        min_value=8, max_value=80,
        value=tuple(saved_prefs.get("size_range", (12, 30))),
    )

    # -------- Amenities --------
    st.sidebar.markdown("### Amenities")
    furnished = st.sidebar.toggle(
        "Furnished", value=saved_prefs.get("furnished", True))
    private_bathroom = st.sidebar.toggle(
        "Private bathroom", value=saved_prefs.get("private_bathroom", True))
    lift = st.sidebar.toggle(
        "Lift in building", value=saved_prefs.get("lift", False))

    # -------- Flatmates --------
    st.sidebar.markdown("### Flatmates")
    flatmates_count = st.sidebar.slider(
        "Preferred number of flatmates",
        min_value=0, max_value=5,
        value=int(saved_prefs.get("flatmates_count", 2)),
    )

    gender_options = ["any", "female", "male", "mixed"]
    default_gender = saved_prefs.get("flatmates_gender", "any")
    if default_gender not in gender_options:
        default_gender = "any"
    flatmates_gender = st.sidebar.selectbox(
        "Preferred flatmate gender",
        options=gender_options,
        index=gender_options.index(default_gender),
    )

    # -------- Importance sliders (1-5) --------
    # These sliders drive the weighted scoring in model.py.
    st.sidebar.markdown("### How important is each criterion? (1–5)")
    weights = {}
    weights["budget"] = st.sidebar.slider(
        "Budget", 1, 5, int(saved_weights.get("budget", 5)))
    weights["size"] = st.sidebar.slider(
        "Size", 1, 5, int(saved_weights.get("size", 3)))
    weights["furnished"] = st.sidebar.slider(
        "Furnished", 1, 5, int(saved_weights.get("furnished", 4)))
    weights["private_bathroom"] = st.sidebar.slider(
        "Private bathroom", 1, 5, int(saved_weights.get("private_bathroom", 4)))
    weights["lift"] = st.sidebar.slider(
        "Lift", 1, 5, int(saved_weights.get("lift", 2)))
    weights["flatmates"] = st.sidebar.slider(
        "Flatmates", 1, 5, int(saved_weights.get("flatmates", 3)))
    weights["location"] = st.sidebar.slider(
        "Location (close to university)", 1, 5, int(saved_weights.get("location", 5)))

    # Bundle the preferences into one dict for easier passing around.
    preferences = {
        "city": city,
        "from": available_from.isoformat(),
        "to": available_to.isoformat(),
        "budget": budget,
        "size_range": list(size_range),
        "furnished": furnished,
        "private_bathroom": private_bathroom,
        "lift": lift,
        "flatmates_count": flatmates_count,
        "flatmates_gender": flatmates_gender,
    }

    # -------- Action buttons --------
    find_clicked = st.sidebar.button(
        "🔍 Find housing", type="primary", use_container_width=True)
    rerank_clicked = st.sidebar.button(
        "♻️ Re-rank with new weights", use_container_width=True)

    # When the user clicks either button, save preferences and run search.
    # "Find housing" forces a fresh API call; "Re-rank" uses cached data.
    if find_clicked or rerank_clicked:
        save_preferences(
            st.session_state.user_email,
            {"preferences": preferences, "weights": weights},
        )
        do_search(preferences, weights, force_refresh=find_clicked)

    return preferences, weights


# ===============================================================
# Search — fetch + rank listings
# ===============================================================

def do_search(preferences, weights, force_refresh=False):
    """Fetch listings from the API (or CSV) and rank them by match score."""
    with st.spinner("Looking up listings…"):
        # Step 1: get the raw listings. get_listings() handles the
        # API call + CSV fallback logic for us.
        raw_listings = get_listings(
            preferences["city"], force_refresh=force_refresh
        )

        # Step 2: find a rough centre point so we can ask OpenStreetMap
        # for nearby universities and supermarkets.
        if len(raw_listings) > 0:
            avg_lat = sum(r["latitude"] for r in raw_listings) / len(raw_listings)
            avg_lon = sum(r["longitude"] for r in raw_listings) / len(raw_listings)
        else:
            # Fallback coordinates if something really went wrong: Berlin.
            avg_lat = 52.52
            avg_lon = 13.40

        amenities = fetch_amenities(avg_lat, avg_lon)

        # Step 3: rank the listings using our scoring model.
        ranked = rank_listings(
            raw_listings, preferences, weights,
            references=amenities["university"],
        )

    # Save the results in session_state so the tabs can read them.
    st.session_state.listings = ranked
    st.session_state.amenities = amenities
    if len(ranked) > 0:
        st.session_state.selected_listing_id = ranked[0]["id"]


# ===============================================================
# Map tab
# ===============================================================

def pin_color(score):
    """Pick a pin colour based on match score."""
    if score >= 80:
        return "green"
    if score >= 50:
        return "orange"
    return "red"


def format_price(row):
    """Return a human-friendly price string like '€900/month'."""
    # Map a few common currency codes to their symbol.
    currency_symbols = {"EUR": "€", "GBP": "£", "USD": "$",
                        "CHF": "CHF ", "AUD": "A$", "INR": "₹"}
    currency = row.get("currency") or "EUR"
    symbol = currency_symbols.get(currency, currency + " ")
    return symbol + str(int(row.get("price", 0)))


def render_map_tab():
    """Draw the Map tab: listing pins + university/supermarket layers."""
    listings = st.session_state.listings
    amenities = st.session_state.amenities

    if len(listings) == 0:
        st.info("Set your preferences in the sidebar and click **Find housing**.")
        return

    # Centre the map on the average coordinates of the current listings.
    avg_lat = sum(r["latitude"] for r in listings) / len(listings)
    avg_lon = sum(r["longitude"] for r in listings) / len(listings)

    # Create the base folium map using free OpenStreetMap tiles.
    fmap = folium.Map(
        location=[avg_lat, avg_lon],
        zoom_start=13,
        tiles="OpenStreetMap",
    )

    # ---- Layer 1: listing pins ----
    listings_layer = folium.FeatureGroup(name="Listings", show=True)
    # MarkerCluster groups nearby pins together when zoomed out.
    cluster = MarkerCluster().add_to(listings_layer)
    for row in listings:
        # HTML that appears when the user clicks a pin.
        popup_html = (
            "<b>" + str(row["title"]) + "</b><br>"
            + format_price(row) + " / month<br>"
            + str(int(row["size_m2"])) + " m²<br>"
            "<b>Match: " + str(row["match_score"]) + "%</b>"
        )
        folium.Marker(
            location=[row["latitude"], row["longitude"]],
            popup=folium.Popup(popup_html, max_width=260),
            tooltip=str(row["match_score"]) + "% — " + str(row["title"]),
            icon=folium.Icon(
                color=pin_color(row["match_score"]),
                icon="home", prefix="fa",
            ),
        ).add_to(cluster)
    listings_layer.add_to(fmap)

    # ---- Layer 2: universities (from OpenStreetMap Overpass) ----
    uni_layer = folium.FeatureGroup(name="Universities", show=True)
    for name, lat, lon in amenities.get("university", []):
        folium.Marker(
            location=[lat, lon],
            tooltip="University: " + name,
            icon=folium.Icon(color="blue", icon="graduation-cap", prefix="fa"),
        ).add_to(uni_layer)
    uni_layer.add_to(fmap)

    # ---- Layer 3: supermarkets (off by default — user can toggle) ----
    market_layer = folium.FeatureGroup(name="Supermarkets", show=False)
    for name, lat, lon in amenities.get("supermarket", []):
        folium.Marker(
            location=[lat, lon],
            tooltip="Supermarket: " + name,
            icon=folium.Icon(color="purple", icon="shopping-cart", prefix="fa"),
        ).add_to(market_layer)
    market_layer.add_to(fmap)

    # Little widget in the top-right for turning layers on/off.
    folium.LayerControl(collapsed=False).add_to(fmap)

    # Actually render the map inside Streamlit.
    st_folium(fmap, height=600, use_container_width=True, returned_objects=[])

    st.caption(
        "🟢 ≥80% match · 🟠 50–79% · 🔴 <50%   ·   🎓 University · 🛒 Supermarket"
    )


# ===============================================================
# Listings tab
# ===============================================================

def yes_no_icon(flag):
    """Return ✅ or ❌ based on a boolean."""
    if flag:
        return "✅"
    return "❌"


def render_listings_tab():
    """Draw the ranked list of listings, one card per listing."""
    listings = st.session_state.listings

    if len(listings) == 0:
        st.info("No listings yet — set your preferences in the sidebar.")
        return

    st.markdown(
        "### Showing " + str(len(listings)) + " listings, ranked by match score"
    )

    for row in listings:
        # `border=True` draws a box around each listing card.
        with st.container(border=True):
            # Two columns: main info on the left, match score on the right.
            col_main, col_score = st.columns([5, 1])

            # ---- Main info ----
            with col_main:
                st.markdown("#### " + str(row["title"]))
                st.caption(
                    "📍 " + str(row["city"]) + "  ·  "
                    "💰 **" + format_price(row) + "/month**  ·  "
                    "📐 " + str(int(row["size_m2"])) + " m²"
                )
                st.write(
                    yes_no_icon(bool(row["furnished"])) + " Furnished  "
                    + yes_no_icon(bool(row["private_bathroom"])) + " Private bathroom  "
                    + yes_no_icon(bool(row["lift"])) + " Lift  · 👥 "
                    + str(row["flatmates_count"]) + " flatmates "
                    "(" + str(row["flatmates_gender"]) + ")"
                )

                # Only show date range if we actually have one.
                if row.get("available_from") and row.get("available_to"):
                    st.caption(
                        "Available " + str(row["available_from"]) +
                        " → " + str(row["available_to"])
                    )

            # ---- Match score ----
            with col_score:
                colour = pin_color(row["match_score"])
                st.metric(label="Match", value=str(row["match_score"]) + "%")
                # A simple coloured progress bar under the number.
                bar_html = (
                    "<div style='height:8px;border-radius:4px;"
                    "background:" + colour + ";"
                    "width:" + str(row["match_score"]) + "%'></div>"
                )
                st.markdown(bar_html, unsafe_allow_html=True)

            # ---- Action buttons ----
            b1, b2, b3 = st.columns([1, 1, 4])
            with b1:
                # "Message landlord" jumps to the Messages tab for this listing.
                if st.button("💬 Message landlord", key="msg_" + str(row["id"])):
                    st.session_state.open_thread_id = row["id"]
                    st.session_state.selected_listing_id = row["id"]
                    # Track clicks so the recommender knows what the user likes.
                    if row["id"] not in st.session_state.viewed_listing_ids:
                        st.session_state.viewed_listing_ids.append(row["id"])
                    st.toast("Conversation opened in the Messages tab.")
            with b2:
                # "Details" expands the card to show the chat + similar listings.
                if st.button("🔎 Details", key="det_" + str(row["id"])):
                    st.session_state.selected_listing_id = row["id"]
                    if row["id"] not in st.session_state.viewed_listing_ids:
                        st.session_state.viewed_listing_ids.append(row["id"])
            with b3:
                # Link to the original source listing (from Nestoria).
                if row.get("listing_url"):
                    st.markdown(
                        "[Open original listing ↗](" + str(row["listing_url"]) + ")"
                    )

            # ---- Expanded details (chat + similar listings) ----
            if st.session_state.selected_listing_id == row["id"]:
                with st.expander("Listing details", expanded=True):
                    # The chat for this listing, inline.
                    render_chat(
                        row, st.session_state.user_email, key_prefix="inline"
                    )

                    # k-NN recommender: show 3 similar listings.
                    similar = find_similar_listings(row, listings, n=3)
                    if len(similar) > 0:
                        st.markdown("##### Similar listings you might like")
                        for sim in similar:
                            st.write(
                                "- **" + str(sim["title"]) + "** — "
                                + format_price(sim) + "/month · "
                                + str(sim["match_score"]) + "% match"
                            )


# ===============================================================
# Messages tab
# ===============================================================

def render_messages_tab():
    """Draw the Messages tab (inbox of conversations + open chat)."""
    # Build a quick lookup: listing_id -> full listing dict.
    # render_inbox uses this to show chat context for each thread.
    listings_by_id = {}
    for row in st.session_state.listings:
        listings_by_id[row["id"]] = row

    render_inbox(st.session_state.user_email, listings_by_id)


# ===============================================================
# Top-level page layout
# ===============================================================

def main():
    """Build the whole page: sidebar + the three tabs."""
    render_sidebar()

    st.title("AbodeX")
    st.caption(
        "Finding housing as an exchange student is hard. "
        "AbodeX ranks real listings by how well they match what *you* need."
    )

    # Three main tabs.
    tab_map, tab_list, tab_msg = st.tabs([
        "🗺️ Map", "🏠 Listings", "💬 Messages",
    ])

    with tab_map:
        render_map_tab()
    with tab_list:
        render_listings_tab()
    with tab_msg:
        render_messages_tab()


# Streamlit runs this file top-to-bottom on every interaction,
# so we just call main() at the end.
main()
