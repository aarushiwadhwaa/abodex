"""
model.py
--------
The machine-learning / scoring part of AbodeX.

There are two machine-learning pieces in this file:

1) MATCH SCORE (weighted scoring model)
   For each apartment, we check how well it matches the student's
   preferences on 7 criteria:
       budget, size, furnished, private bathroom,
       lift, flatmates, distance to university
   Each criterion gets a score from 0 to 1 (0 = no match, 1 = perfect).
   We then multiply each sub-score by how IMPORTANT that criterion is
   (the 1-5 slider in the sidebar). The final match score is the
   weighted average, rescaled to 0-100%.

2) SIMILAR LISTINGS (k-nearest-neighbours recommender)
   When the student clicks a listing, we find 3 other listings that
   look similar (price, size, location, amenities). We use scikit-learn's
   NearestNeighbors, which is a classic unsupervised ML algorithm: it
   represents each listing as a vector of numbers and finds the vectors
   closest to the target's vector.
"""

from geopy.distance import geodesic
from sklearn.neighbors import NearestNeighbors
from sklearn.preprocessing import MinMaxScaler


# ===============================================================
# Individual scoring functions
# (each one returns a number between 0 and 1)
# ===============================================================

def budget_score(price, budget):
    """Score how well a listing's price matches the student's budget.

    Rules:
      - Price at or below budget = perfect (1.0)
      - Price above budget = linear penalty
      - Price more than 2x the budget = 0
    """
    # If the student didn't set a budget, don't penalise.
    if budget <= 0:
        return 1.0

    # Under budget -> full marks.
    if price <= budget:
        return 1.0

    # Over budget -> score drops as the overshoot grows.
    score = 1.0 - (price - budget) / budget

    # Clip at 0 so we never return a negative number.
    if score < 0:
        return 0.0
    return score


def size_score(size, min_size, max_size):
    """Score how well the listing size fits the student's size range.

    Inside the range -> 1.0.
    Outside the range -> score decreases with distance from the range.
    """
    # Perfectly inside the desired range.
    if min_size <= size <= max_size:
        return 1.0

    # Outside the range: figure out how far off we are.
    range_width = max(max_size - min_size, 1)
    if size < min_size:
        gap = min_size - size
    else:
        gap = size - max_size

    score = 1.0 - gap / range_width
    if score < 0:
        return 0.0
    return score


def boolean_score(has_feature, wants_feature):
    """Score for a yes/no feature like 'furnished' or 'lift'.

    If the student doesn't want the feature, every listing gets 1.0
    (we don't penalise for having something they don't care about).
    If they do want it, only listings that have it get 1.0.
    """
    if not wants_feature:
        return 1.0  # student doesn't care
    if has_feature:
        return 1.0  # student wants it and listing has it
    return 0.0      # student wants it and listing doesn't have it


def flatmates_score(listing_count, listing_gender,
                    wants_count, wants_gender):
    """Combined score for flatmate count + gender preference.

    We compute two sub-scores (count and gender) and average them.
    """
    # --- Count part ---
    # Exact match = 1.0; each flatmate off loses 0.25.
    count_diff = abs(listing_count - wants_count)
    count_part = 1.0 - 0.25 * count_diff
    if count_part < 0:
        count_part = 0.0

    # --- Gender part ---
    if wants_gender == "any":
        # Student has no preference -> full marks.
        gender_part = 1.0
    elif listing_gender == wants_gender:
        # Exact gender match.
        gender_part = 1.0
    elif listing_gender == "mixed" and wants_gender in ("male", "female"):
        # Mixed flat when student prefers one gender: half credit.
        gender_part = 0.5
    else:
        gender_part = 0.0

    # Average the two sub-scores.
    return (count_part + gender_part) / 2


def location_score(lat, lon, reference_points, cutoff_km=5.0):
    """Score based on distance to the nearest reference (usually a university).

    Closer = higher score. Beyond `cutoff_km` = 0.
    """
    # No reference points (e.g. Overpass was down) -> neutral 0.5
    if len(reference_points) == 0:
        return 0.5

    # Measure distance from the listing to each university, in km.
    distances_km = []
    for name, ref_lat, ref_lon in reference_points:
        km = geodesic((lat, lon), (ref_lat, ref_lon)).km
        distances_km.append(km)

    nearest_km = min(distances_km)

    # Linear score: 0 km -> 1.0, `cutoff_km` km -> 0.0.
    score = 1.0 - nearest_km / cutoff_km
    if score < 0:
        return 0.0
    return score


# ===============================================================
# Combine the individual scores into one 0-100 match score
# ===============================================================

def compute_match_score(listing, preferences, weights, references=None):
    """Return a 0-100 match score for one listing.

    Three steps:
      1. Compute 7 sub-scores (one per criterion), each 0 to 1.
      2. Multiply each sub-score by its importance weight (1-5).
      3. Weighted-average them, then scale to 0-100.
    """
    # ---- Step 1: calculate each of the 7 sub-scores ----
    s_budget = budget_score(
        listing.get("price", 0) or 0,
        preferences.get("budget", 0) or 0,
    )

    size_range = preferences.get("size_range", (0, 200))
    s_size = size_score(
        listing.get("size_m2", 0) or 0,
        size_range[0],
        size_range[1],
    )

    s_furnished = boolean_score(
        bool(listing.get("furnished")),
        preferences.get("furnished", False),
    )
    s_bathroom = boolean_score(
        bool(listing.get("private_bathroom")),
        preferences.get("private_bathroom", False),
    )
    s_lift = boolean_score(
        bool(listing.get("lift")),
        preferences.get("lift", False),
    )

    s_flatmates = flatmates_score(
        int(listing.get("flatmates_count") or 0),
        listing.get("flatmates_gender") or "mixed",
        int(preferences.get("flatmates_count", 0) or 0),
        preferences.get("flatmates_gender", "any"),
    )

    if references is None:
        references = []
    s_location = location_score(
        float(listing.get("latitude") or 0),
        float(listing.get("longitude") or 0),
        references,
    )

    # ---- Step 2: read the importance weights (1-5 sliders) ----
    # If a weight is missing we default to 3 (neutral).
    w_budget = weights.get("budget", 3)
    w_size = weights.get("size", 3)
    w_furnished = weights.get("furnished", 3)
    w_bathroom = weights.get("private_bathroom", 3)
    w_lift = weights.get("lift", 3)
    w_flatmates = weights.get("flatmates", 3)
    w_location = weights.get("location", 3)

    # ---- Step 3: weighted average ----
    # Add up each sub-score multiplied by its weight.
    weighted_sum = (
        s_budget * w_budget
        + s_size * w_size
        + s_furnished * w_furnished
        + s_bathroom * w_bathroom
        + s_lift * w_lift
        + s_flatmates * w_flatmates
        + s_location * w_location
    )

    # Total weight — used to normalise to 0-1.
    total_weight = (
        w_budget + w_size + w_furnished + w_bathroom
        + w_lift + w_flatmates + w_location
    )

    if total_weight == 0:
        return 0

    # Scale to 0-100 and round to a whole number.
    final = (weighted_sum / total_weight) * 100
    return int(round(final))


# ===============================================================
# Rank all listings by match score
# ===============================================================

def rank_listings(listings, preferences, weights, references=None):
    """Score every listing and sort from best match to worst.

    Returns a NEW list — doesn't modify the original.
    """
    scored = []
    for listing in listings:
        # Copy so we don't mutate the original dict.
        copy = dict(listing)
        copy["match_score"] = compute_match_score(
            listing, preferences, weights, references=references
        )
        scored.append(copy)

    # Sort by match_score, highest first. `reverse=True` = descending.
    scored.sort(key=lambda row: row["match_score"], reverse=True)
    return scored


# ===============================================================
# k-Nearest Neighbours — the "Similar listings" recommender
# ===============================================================

def find_similar_listings(target, pool, n=3):
    """Return the `n` listings most similar to `target`.

    How it works:
      1. Turn every listing into a vector of numbers (price, size, ...).
      2. Scale all numbers to the 0-1 range so big numbers (like price)
         don't drown out small ones (like 0/1 flags).
      3. Use scikit-learn's NearestNeighbors to find the closest ones
         by Euclidean distance.
    """
    if len(pool) == 0:
        return []

    # Which fields we'll use to measure "similarity".
    feature_names = [
        "price", "size_m2",
        "furnished", "private_bathroom", "lift",
        "flatmates_count",
        "latitude", "longitude",
    ]

    # Build a 2D list: one row per listing, one column per feature.
    matrix = []
    for row in pool:
        values = []
        for name in feature_names:
            v = row.get(name)
            if v is None:
                v = 0
            values.append(float(v))
        matrix.append(values)

    # Same thing for the target listing we're comparing against.
    target_values = []
    for name in feature_names:
        v = target.get(name)
        if v is None:
            v = 0
        target_values.append(float(v))

    # Why scaling matters: price is around 1000, but 'furnished' is 0/1.
    # Without scaling, the algorithm would think a 50-unit price
    # difference matters way more than a furnished/unfurnished mismatch.
    # MinMaxScaler rescales every column to be between 0 and 1.
    scaler = MinMaxScaler()
    matrix_scaled = scaler.fit_transform(matrix)
    target_scaled = scaler.transform([target_values])

    # We ask for n+1 neighbours because the target listing itself is
    # always its own nearest neighbour (distance 0), and we'll skip it.
    k = n + 1
    if k > len(pool):
        k = len(pool)

    # Fit the model and query it for the k closest listings.
    nn = NearestNeighbors(n_neighbors=k, metric="euclidean")
    nn.fit(matrix_scaled)
    _, indices = nn.kneighbors(target_scaled)

    # Walk through the returned indices, skip the target itself, and
    # collect up to `n` neighbour listings.
    neighbours = []
    for i in indices[0]:
        candidate = pool[i]
        if candidate.get("id") != target.get("id"):
            neighbours.append(candidate)
        if len(neighbours) >= n:
            break
    return neighbours
