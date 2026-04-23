# AbodeX — Housing Finder for Exchange Students

AbodeX is a Streamlit web app that helps exchange students find housing worldwide.
Students enter their preferences and stay dates, the app fetches real listings,
ranks them with a machine-learning match score, displays them on an interactive
map with nearby universities and supermarkets, and lets students message
landlords directly inside the app.

## Problem

Finding accommodation as an exchange student is difficult: constraints on
budget, dates, flatmate preferences, proximity to the university and specific
amenities rarely line up with what generic listing sites show. AbodeX lets
students personalise the search and ranks listings by how well they match
what *they* need.

## Features

- **Preference form** — city, budget range, stay dates, furnished / private
  bathroom / lift toggles, flatmate count & gender, size range, plus an
  importance slider (1–5) for each criterion.
- **Ranked listings** — each listing gets a 0–100% match score computed by
  a weighted scoring model; results are sorted best-first.
- **Interactive map** — folium map with colour-coded listing pins
  (green ≥80%, orange 50–79%, red <50%), plus toggleable layers for nearby
  universities and supermarkets from the OpenStreetMap Overpass API.
- **Messaging** — per-listing chat thread stored in SQLite with
  left/right chat-bubble UI, conversation inbox, and auto-reply from the
  landlord for demo purposes.
- **Machine learning** — weighted multi-criterion scoring (NumPy + scikit-learn
  MinMaxScaler) plus a k-nearest-neighbours "Similar listings" recommender
  that surfaces comparable rooms based on the listings the user clicks on.
- **Live re-ranking** — tweak importance weights and re-rank instantly
  without re-fetching data.

## Tech stack

- Python 3.10+
- Streamlit for the UI
- SQLite (stdlib `sqlite3`) for listings / preferences / messages
- folium + streamlit-folium for the map
- scikit-learn + NumPy for the ranking + k-NN recommender
- requests for the Nestoria and OpenStreetMap Overpass APIs
- geopy for geographic distance calculations

## Data source

AbodeX fetches real listings from the **Nestoria public API**
(https://www.nestoria.com/help/api-tech). Nestoria is a housing search
engine that covers many countries including the UK, Germany, Spain,
France, Italy, Australia and India. The API is free, requires no key,
and returns results in JSON.

If the Nestoria API is unreachable or rate-limits the request, AbodeX
falls back to a small bundled CSV (`mock_listings.csv`) so the app
remains usable offline. This is a defensive design choice — not our
primary data source.

## Project layout

```
.
├── app.py                    # Streamlit UI, tabs, sidebar
├── data.py                   # API fetching, mock fallback, SQLite CRUD
├── model.py                  # Scoring and k-NN recommender
├── messaging.py              # Chat UI + message helpers
├── mock_listings.csv         # Fallback dataset (25 listings in CH cities)
├── contribution_matrix.csv   # Who contributed what
├── requirements.txt          # Pip dependencies
└── README.md                 # This file
```

## Setup

```bash
# 1. Clone the repo and enter the folder
git clone <your-repo-url>
cd "CS - Group Project"

# 2. (Optional but recommended) create a virtual environment
python -m venv .venv
source .venv/bin/activate        # macOS / Linux
# .venv\Scripts\activate         # Windows

# 3. Install dependencies
pip install -r requirements.txt

# 4. Run the app
streamlit run app.py
```

The app opens in the browser at `http://localhost:8501`.

On first run the SQLite database `abodex.db` is created automatically.
If the Flatfox API is unreachable or rate-limited, AbodeX transparently
falls back to the bundled `mock_listings.csv`.

## How to use

1. Open the app with `streamlit run app.py`.
2. In the sidebar, set the city (e.g. `Zurich`), budget, dates, and
   amenity preferences. Drag the **importance** sliders to tell AbodeX
   what matters most to you.
3. Click **Find housing**. Within a couple of seconds you'll see:
   - The **Map** tab with listing pins colour-coded by match score.
   - The **Listings** tab with ranked cards showing match badges, key
     amenities, and action buttons.
   - The **Messages** tab once you've started a conversation.
4. Click **Message landlord** on any listing to open a chat thread.

## Screenshot

_(Replace this placeholder with a screenshot of the running app.)_

![AbodeX screenshot placeholder](docs/screenshot.png)

## Team

| Member   | Email                       |
|----------|-----------------------------|
| Aarushi  | aarushi.wadhwa@gmail.com    |
| Sienna   | (add email)                 |
| Gisele   | (add email)                 |

Per-feature contributions are tracked in
[`contribution_matrix.csv`](contribution_matrix.csv).

## Demo video

A 4-minute demo (no AI-generated voiceover) walking through:
- the problem statement,
- the preference form + re-ranking,
- the interactive map,
- messaging, and
- the ML scoring + recommendations,
is linked in the project submission.

## License

Educational use only. Listings fetched via Flatfox's public API remain
the property of their respective owners.
