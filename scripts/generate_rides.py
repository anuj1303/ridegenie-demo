#!/usr/bin/env python3
"""Generate synthetic Indian ride-hailing trips -> rides.csv.
Raw schema keeps only keys + metrics; the enriched SQL layer joins ride_zones for geo.
"""
import csv, random, math, datetime as dt
random.seed(7)

N_RIDES = 200000
START = dt.datetime(2026, 4, 1)
END = dt.datetime(2026, 5, 28, 23, 59)
SPAN_SEC = int((END - START).total_seconds())

# ---- load zones, group by city, build weighted pickup pools ----
zones = []
with open("ride_zones.csv", encoding="utf-8") as f:
    for r in csv.DictReader(f):
        r["lat"] = float(r["lat"]); r["lon"] = float(r["lon"])
        r["city_weight"] = int(r["city_weight"]); r["pop_weight"] = int(r["pop_weight"])
        zones.append(r)

cities = sorted({z["city"] for z in zones})
by_city = {c: [z for z in zones if z["city"] == c] for c in cities}
city_weights = {c: by_city[c][0]["city_weight"] for c in cities}
# weighted pickup pool per city (repeat zone by pop_weight)
pick_pool = {c: [z for z in by_city[c] for _ in range(z["pop_weight"])] for c in cities}


def _hav(a_lat, a_lon, b_lat, b_lon):
    import math
    R = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dphi = math.radians(b_lat - a_lat); dl = math.radians(b_lon - a_lon)
    h = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(h))

# Precompute each zone's K nearest neighbours within its city -> realistic LOCAL rides
K_NEAR = 12
neighbors = {}  # pincode -> list of zone dicts (nearest within city)
for c in cities:
    zs = by_city[c]
    for z in zs:
        others = sorted(zs, key=lambda o: _hav(z["lat"], z["lon"], o["lat"], o["lon"]))
        neighbors[z["pincode"]] = others[:K_NEAR] if len(others) > 1 else zs

VEHICLES = [("Auto", 30, 30, 12, 35), ("Bike", 22, 20, 7, 25),
            ("Mini", 25, 50, 13, 60), ("Sedan", 16, 70, 17, 90), ("SUV", 7, 100, 22, 130)]
veh_names = [v[0] for v in VEHICLES]
veh_w = [v[1] for v in VEHICLES]
veh_econ = {v[0]: (v[2], v[3], v[4]) for v in VEHICLES}  # base, per_km, min

PAYMENTS = ["UPI", "Cash", "Card", "Wallet"]
PAY_W = [55, 22, 12, 11]

# hour-of-day weights (morning + evening peaks)
HOUR_W = [2,1,1,1,1,2, 4,7,10,9,7,6, 6,5,5,6, 7,10,11,9, 7,6,4,3]

def haversine(a_lat, a_lon, b_lat, b_lon):
    R = 6371.0
    p1, p2 = math.radians(a_lat), math.radians(b_lat)
    dphi = math.radians(b_lat - a_lat); dl = math.radians(b_lon - a_lon)
    h = math.sin(dphi/2)**2 + math.cos(p1)*math.cos(p2)*math.sin(dl/2)**2
    return 2*R*math.asin(math.sqrt(h))

def rand_hour():
    return random.choices(range(24), weights=HOUR_W)[0]

DRIVERS = [f"DRV{n:05d}" for n in range(1, 3501)]
CUSTOMERS = [f"CUST{n:06d}" for n in range(1, 18001)]

def surge_for(hour):
    peak = hour in (8, 9, 10, 17, 18, 19, 20)
    if peak:
        return random.choices([1.0, 1.2, 1.5, 1.8, 2.0], weights=[20, 30, 28, 15, 7])[0]
    return random.choices([1.0, 1.2, 1.5], weights=[78, 17, 5])[0]

city_list = list(city_weights.keys())
city_wt = [city_weights[c] for c in city_list]

rows = []
for i in range(1, N_RIDES + 1):
    city = random.choices(city_list, weights=city_wt)[0]
    pu = random.choice(pick_pool[city])
    if random.random() < 0.22:
        do = pu
    else:
        do = random.choice(neighbors[pu["pincode"]])  # local drop-off (nearest zones)
    if do["pincode"] == pu["pincode"]:
        dist = round(random.uniform(0.8, 3.5), 2)
    else:
        dist = haversine(pu["lat"], pu["lon"], do["lat"], do["lon"])
        dist = round(min(40.0, max(0.5, dist * random.uniform(0.9, 1.25))), 2)

    veh = random.choices(veh_names, weights=veh_w)[0]
    base, per_km, min_fare = veh_econ[veh]
    hour = rand_hour()
    day_offset = random.randint(0, (END - START).days)
    # weekends slightly busier evenings — keep simple: uniform day
    pickup = START + dt.timedelta(days=day_offset, hours=hour,
                                  minutes=random.randint(0, 59), seconds=random.randint(0, 59))
    surge = surge_for(hour)
    speed = random.uniform(16, 28)  # km/h with city traffic
    duration = round(dist / speed * 60 + random.uniform(1, 6), 1)  # + pickup/wait
    dropoff = pickup + dt.timedelta(minutes=duration)
    booking = random.choice([5, 7, 10])
    fare = base + per_km * dist
    fare = max(min_fare, fare) * surge + booking
    fare = round(fare)  # whole rupees
    pay = random.choices(PAYMENTS, weights=PAY_W)[0]
    rating = random.choices([5, 4, 3, 2, 1, None], weights=[55, 22, 8, 4, 3, 8])[0]

    rows.append([
        f"RIDE{i:08d}", pickup.strftime("%Y-%m-%d %H:%M:%S"), dropoff.strftime("%Y-%m-%d %H:%M:%S"),
        pu["pincode"], do["pincode"], veh, pay, dist, duration, fare, surge,
        "" if rating is None else rating, random.choice(DRIVERS), random.choice(CUSTOMERS),
    ])

with open("rides.csv", "w", newline="", encoding="utf-8") as f:
    w = csv.writer(f)
    w.writerow(["ride_id", "pickup_ts", "dropoff_ts", "pickup_pincode", "dropoff_pincode",
                "vehicle_type", "payment_method", "distance_km", "duration_min", "fare_inr",
                "surge_multiplier", "rating", "driver_id", "customer_id"])
    w.writerows(rows)

# quick stats
tot_fare = sum(r[9] for r in rows)
from collections import Counter
print("rides:", len(rows))
print("total fare INR: {:,.0f}".format(tot_fare), "| avg fare:", round(tot_fare/len(rows), 1))
print("vehicle mix:", dict(Counter(r[5] for r in rows)))
print("payment mix:", dict(Counter(r[6] for r in rows)))
print("avg distance km:", round(sum(r[7] for r in rows)/len(rows), 2))
