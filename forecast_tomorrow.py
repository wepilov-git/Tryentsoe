import os
import time
import base64
import sqlite3
from datetime import datetime, timezone
import requests
import numpy as np
import pandas as pd

WORK_DIR = "/storage/emulated/0/1"
os.chdir(WORK_DIR)
DB_PATH = os.path.join(WORK_DIR, "eurostat_weather_2014_now.db")

conn = sqlite3.connect(DB_PATH)
conn.execute("PRAGMA journal_mode = WAL;")
conn.execute("PRAGMA synchronous = NORMAL;")

with conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS dam_weather_forecast (
            created_at TEXT,
            time TEXT,
            Geo_Code TEXT,
            Country TEXT,
            Year INTEGER,
            temp_weighted REAL,
            at_solar_weighted REAL,
            hdd_18 REAL,
            cdd_21 REAL,
            solar_city_weighted REAL,
            wind_city_weighted REAL,
            wind100_mean REAL,
            wind100_p3 REAL,
            solar_hub_ghi REAL,
            solar_hub_dni REAL,
            cloud_hub_mean REAL,
            solar_mw REAL,
            wind_total_mw REAL,
            solar_expected_mw REAL,
            wind_expected_mw REAL,
            PRIMARY KEY (created_at, Geo_Code, time)
        );
    """)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_forecast_time ON dam_weather_forecast (time, Geo_Code);")

ecmwf_url = base64.b64decode("aHR0cHM6Ly9hcGkub3Blbi1tZXRlby5jb20vdjEvZWNtd2Y=").decode()
headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36", "Accept": "application/json"}

run_ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:00:00")
print(f"Завантаження прогнозу ECMWF IFS (випуск {run_ts} UTC)...")

weights_df = pd.read_sql_query("""
    SELECT DISTINCT WMO_Code, Geo_Code, Country, Weight_Country, lat, lon
    FROM city_weights
    WHERE WMO_Code IS NOT NULL AND Geo_Code IS NOT NULL AND lat IS NOT NULL AND lon IS NOT NULL;
""", conn)
weights_df["WMO_Code"] = weights_df["WMO_Code"].astype(str).str.strip().str.zfill(5)
weights_df["w_norm"] = weights_df["Weight_Country"] / weights_df.groupby("Geo_Code")["Weight_Country"].transform("sum")
geo_to_country = dict(zip(weights_df["Geo_Code"], weights_df["Country"]))

unique_stations = weights_df.drop_duplicates(subset=["WMO_Code"]).reset_index(drop=True)
print(f"Опитування ECMWF для {len(unique_stations)} міст...")

BATCH_SIZE = 25
city_fc_records = []

for i in range(0, len(unique_stations), BATCH_SIZE):
    batch = unique_stations.iloc[i:i + BATCH_SIZE]
    params = {
        "latitude": ",".join(batch["lat"].round(4).astype(str)),
        "longitude": ",".join(batch["lon"].round(4).astype(str)),
        "hourly": "temperature_2m,relative_humidity_2m,wind_speed_10m,shortwave_radiation",
        "wind_speed_unit": "ms",
        "forecast_days": 3,
        "timezone": "UTC"
    }

    for attempt in range(4):
        try:
            r = requests.get(ecmwf_url, params=params, headers=headers, timeout=45)
            body = r.text.strip()
            if r.status_code == 200 and (body.startswith("{") or body.startswith("[")):
                payload = r.json()
                if isinstance(payload, dict):
                    payload = [payload]
                for idx_b, item in enumerate(payload):
                    wmo = batch.iloc[idx_b]["WMO_Code"]
                    h = item.get("hourly", {})
                    for t_iso, tm, rh, ws, sr in zip(
                        h.get("time", []),
                        h.get("temperature_2m", []),
                        h.get("relative_humidity_2m", []),
                        h.get("wind_speed_10m", []),
                        h.get("shortwave_radiation", [])
                    ):
                        if tm is not None:
                            city_fc_records.append((
                                t_iso.replace("T", " ") + ":00",
                                wmo,
                                float(tm),
                                float(rh) if rh is not None else 70.0,
                                float(ws) if ws is not None else 3.0,
                                float(sr) if sr is not None else 0.0
                            ))
                break
            elif r.status_code == 429:
                time.sleep(60)
            else:
                time.sleep(5)
        except Exception:
            time.sleep(5)
    time.sleep(0.5)

df_city = pd.DataFrame(city_fc_records, columns=["time", "WMO_Code", "temp", "rhum", "wspd_ms", "srad"])
assert not df_city.empty, "Не вдалося отримати прогноз ECMWF для міст!"

df_city = df_city.merge(weights_df[["WMO_Code", "Geo_Code", "w_norm"]], on="WMO_Code", how="inner")

temp = df_city["temp"].to_numpy(dtype=np.float32)
rhum = df_city["rhum"].to_numpy(dtype=np.float32)
wspd_ms = df_city["wspd_ms"].to_numpy(dtype=np.float32)
srad = df_city["srad"].to_numpy(dtype=np.float32)
w = df_city["w_norm"].to_numpy(dtype=np.float32)

e_vapor = (rhum / 100.0) * 6.105 * np.exp((17.27 * temp) / (237.7 + temp))
at_solar = temp + 0.33 * e_vapor - 0.70 * wspd_ms + 0.008 * srad - 4.00

df_city["w_temp"] = temp * w
df_city["w_at_solar"] = at_solar * w
df_city["w_solar"] = srad * w
df_city["w_wind"] = wspd_ms * w

agg_city = df_city.groupby(["time", "Geo_Code"], as_index=False).agg(
    temp_weighted=("w_temp", "sum"),
    at_solar_weighted=("w_at_solar", "sum"),
    solar_city_weighted=("w_solar", "sum"),
    wind_city_weighted=("w_wind", "sum"),
)
agg_city["hdd_18"] = np.maximum(0.0, 18.0 - agg_city["at_solar_weighted"])
agg_city["cdd_21"] = np.maximum(0.0, agg_city["at_solar_weighted"] - 21.0)

hubs_meta = pd.read_sql_query("SELECT Hub_ID, Geo_Code, Hub_Type, Weight_Hub, lat, lon FROM res_hubs;", conn)
hubs_meta["Hub_Group"] = np.where(hubs_meta["Hub_Type"].str.startswith("WIND"), "WIND", "SOLAR")
hubs_meta["hw_norm"] = hubs_meta["Weight_Hub"] / hubs_meta.groupby(["Geo_Code", "Hub_Group"])["Weight_Hub"].transform("sum")

print(f"Опитування ECMWF для {len(hubs_meta)} хабів ВДЕ...")
params_h = {
    "latitude": ",".join(hubs_meta["lat"].round(4).astype(str)),
    "longitude": ",".join(hubs_meta["lon"].round(4).astype(str)),
    "hourly": "wind_speed_100m,shortwave_radiation,direct_radiation,cloud_cover",
    "wind_speed_unit": "ms",
    "forecast_days": 3,
    "timezone": "UTC"
}

hub_fc_records = []
for attempt in range(4):
    try:
        r = requests.get(ecmwf_url, params=params_h, headers=headers, timeout=45)
        body = r.text.strip()
        if r.status_code == 200 and (body.startswith("{") or body.startswith("[")):
            payload = r.json()
            if isinstance(payload, dict):
                payload = [payload]
            for idx_h, item in enumerate(payload):
                h_id = hubs_meta.iloc[idx_h]["Hub_ID"]
                h = item.get("hourly", {})
                for t_iso, wv, sr, dr, cl in zip(
                    h.get("time", []),
                    h.get("wind_speed_100m", []),
                    h.get("shortwave_radiation", []),
                    h.get("direct_radiation", []),
                    h.get("cloud_cover", [])
                ):
                    hub_fc_records.append((
                        t_iso.replace("T", " ") + ":00",
                        h_id,
                        float(wv) if wv is not None else 0.0,
                        float(sr) if sr is not None else 0.0,
                        float(dr) if dr is not None else 0.0,
                        float(cl) if cl is not None else 50.0
                    ))
            break
        elif r.status_code == 429:
            time.sleep(60)
        else:
            time.sleep(5)
    except Exception:
        time.sleep(5)

df_hubs = pd.DataFrame(hub_fc_records, columns=["time", "Hub_ID", "wind_100m", "srad", "drad", "cloud"])
if not df_hubs.empty:
    df_hubs = df_hubs.merge(hubs_meta[["Hub_ID", "Geo_Code", "Hub_Group", "hw_norm"]], on="Hub_ID", how="inner")

