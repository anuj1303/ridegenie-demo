#!/usr/bin/env python3
"""Build a broad nationwide ride_zones.csv from GeoNames IN.txt.
City = GeoNames district (admin2) — accurate names, no prefix guessing.
Picks the most-urbanised districts (by #pincodes) for wide national coverage.
GeoNames IN.txt TSV: 0 country 1 pincode 2 place 3 state(admin1) 5 district(admin2) 9 lat 10 lon
"""
import csv, random
from collections import defaultdict
random.seed(11)

N_DISTRICTS = 150     # how many districts (cities) to include
PER_CITY    = 35      # max pincodes per district
DELTA       = 0.55    # deg (~60km) median-distance outlier filter

# Normalise GeoNames sub-districts to a single recognisable city name
CANONICAL = {
    "New Delhi": "Delhi", "Central Delhi": "Delhi", "South Delhi": "Delhi",
    "North Delhi": "Delhi", "West Delhi": "Delhi", "East Delhi": "Delhi",
    "North West Delhi": "Delhi", "South West Delhi": "Delhi", "North East Delhi": "Delhi",
    "South East Delhi": "Delhi", "Shahdara": "Delhi",
    "Mumbai Suburban": "Mumbai", "Bengaluru Urban": "Bengaluru",
    "Gautam Buddha Nagar": "Noida", "Gurgaon": "Gurugram",
    "Kamrup Metropolitan": "Guwahati", "Kamrup": "Guwahati",
}

# Known big cities -> ride-demand weight (canonical city name)
METRO_WEIGHTS = {
    "Bengaluru": 22, "Mumbai": 20, "Delhi": 20, "Hyderabad": 16, "Chennai": 14,
    "Kolkata": 12, "Pune": 12, "Ahmedabad": 10, "Thane": 8, "Jaipur": 8, "Surat": 7,
    "Lucknow": 7, "Kanpur Nagar": 6, "Nagpur": 6, "Indore": 6, "Bhopal": 5,
    "Patna": 6, "Gurugram": 7, "Noida": 7, "Ghaziabad": 6, "Coimbatore": 5,
    "Ernakulam": 6, "Visakhapatnam": 5, "Vadodara": 5, "Guwahati": 4, "Khordha": 4,
    "Thiruvananthapuram": 5, "Mysuru": 5, "Ludhiana": 5, "Agra": 5, "Nashik": 5,
    "Rajkot": 4, "Varanasi": 5, "Ranchi": 4, "Faridabad": 5, "Meerut": 4,
    "Amritsar": 4, "Jodhpur": 4, "Madurai": 4, "Vijayawada": 4, "Chandigarh": 5,
    "Dehradun": 4, "Tiruchirappalli": 3, "Kozhikode": 4,
}

# dedupe by pincode -> (place, state, district, lat, lon)
seen = {}
with open("IN.txt", encoding="utf-8") as f:
    for r in csv.reader(f, delimiter="\t"):
        if len(r) < 11:
            continue
        pin, place, state, district = r[1].strip(), r[2].strip(), r[3].strip(), r[5].strip()
        try:
            lat, lon = float(r[9]), float(r[10])
        except ValueError:
            continue
        if not district:
            continue
        seen.setdefault(pin, (place, state, district, lat, lon))

# group by (state, CANONICAL city) so fragmented metros (e.g. Delhi sub-districts) aggregate
districts = defaultdict(list)
for pin, (place, state, district, lat, lon) in seen.items():
    city = CANONICAL.get(district, district)
    districts[(state, city)].append((pin, place, lat, lon))

# rank by #pincodes, keep top N_DISTRICTS, and always include known metros
ranked = sorted(districts.items(), key=lambda kv: len(kv[1]), reverse=True)[:N_DISTRICTS]
chosen_keys = {k for k, _ in ranked}
for k, v in districts.items():
    if k[1] in METRO_WEIGHTS and k not in chosen_keys:
        ranked.append((k, v)); chosen_keys.add(k)

def median(xs):
    xs = sorted(xs); n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2

out = []
for (state, district), pins in ranked:
    mlat = median([p[2] for p in pins]); mlon = median([p[3] for p in pins])
    pins = [p for p in pins if abs(p[2] - mlat) <= DELTA and abs(p[3] - mlon) <= DELTA]
    random.shuffle(pins)
    city = CANONICAL.get(district, district)
    w = METRO_WEIGHTS.get(city, max(2, min(6, len(pins) // 10)))
    ztype = "Metro" if city in METRO_WEIGHTS else "City"
    for pin, place, lat, lon in pins[:PER_CITY]:
        out.append({
            "pincode": pin, "lat": round(lat, 6), "lon": round(lon, 6),
            "locality": place or city, "city": city, "state": state,
            "zone_type": ztype, "city_weight": w, "pop_weight": random.randint(1, 10),
        })

out.sort(key=lambda x: (x["city"], x["pincode"]))
with open("ride_zones.csv", "w", newline="", encoding="utf-8") as f:
    wtr = csv.DictWriter(f, fieldnames=["pincode", "lat", "lon", "locality", "city",
                                        "state", "zone_type", "city_weight", "pop_weight"])
    wtr.writeheader(); wtr.writerows(out)

print("total zones:", len(out))
print("distinct cities:", len({z["city"] for z in out}))
print("distinct states:", len({z["state"] for z in out}))
top = sorted(districts.items(), key=lambda kv: len(kv[1]), reverse=True)[:12]
print("biggest districts:", [(d, len(p)) for (s, d), p in top])
