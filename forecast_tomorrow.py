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

    df_w = df_hubs[df_hubs["Hub_Group"] == "WIND"].copy()
    if not df_w.empty:
        w100 = df_w["wind_100m"].to_numpy(np.float32)
        hw = df_w["hw_norm"].to_numpy(np.float32)
        w_eff = np.where(w100 > 25.0, 0.0, np.minimum(w100, 13.5))
        df_w["w_mean"], df_w["w_p3"] = w100 * hw, ((w_eff ** 3) / (13.5 ** 3)) * hw
        agg_city = agg_city.merge(df_w.groupby(["time", "Geo_Code"], as_index=False).agg(wind100_mean=("w_mean", "sum"), wind100_p3=("w_p3", "sum")), on=["time", "Geo_Code"], how="left")

    df_s = df_hubs[df_hubs["Hub_Group"] == "SOLAR"].copy()
    if not df_s.empty:
        hs = df_s["hw_norm"].to_numpy(np.float32)
        df_s["s_ghi"], df_s["s_dni"], df_s["s_cld"] = df_s["srad"].to_numpy(np.float32) * hs, df_s["drad"].to_numpy(np.float32) * hs, df_s["cloud"].to_numpy(np.float32) * hs
        agg_city = agg_city.merge(df_s.groupby(["time", "Geo_Code"], as_index=False).agg(solar_hub_ghi=("s_ghi", "sum"), solar_hub_dni=("s_dni", "sum"), cloud_hub_mean=("s_cld", "sum")), on=["time", "Geo_Code"], how="left")

for col in ["wind100_mean", "wind100_p3", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean"]:
    if col not in agg_city.columns:
        agg_city[col] = None

agg_city["Country"], agg_city["Year"], agg_city["created_at"] = agg_city["Geo_Code"].map(geo_to_country), agg_city["time"].str[:4].astype(int), run_ts
cap_df = pd.read_sql_query("SELECT Geo_Code, Year, solar_mw, wind_total_mw FROM entsoe_installed_capacity;", conn)
agg_city = agg_city.merge(cap_df, on=["Geo_Code", "Year"], how="left")
agg_city["solar_expected_mw"] = ((agg_city["solar_hub_ghi"].fillna(agg_city["solar_city_weighted"]).fillna(0.0) / 1000.0) * agg_city["solar_mw"].fillna(0.0)).round(1)
agg_city["wind_expected_mw"] = (agg_city["wind100_p3"].fillna(0.0) * agg_city["wind_total_mw"].fillna(0.0)).round(1)

for c in ["temp_weighted", "at_solar_weighted", "hdd_18", "cdd_21", "wind_city_weighted", "wind100_mean"]:
    agg_city[c] = pd.to_numeric(agg_city[c], errors="coerce").round(2)
agg_city["wind100_p3"] = pd.to_numeric(agg_city["wind100_p3"], errors="coerce").round(4)
for c in ["solar_city_weighted", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean"]:
    agg_city[c] = pd.to_numeric(agg_city[c], errors="coerce").round(1)

cols_final = ["created_at", "time", "Geo_Code", "Country", "Year", "temp_weighted", "at_solar_weighted", "hdd_18", "cdd_21", "solar_city_weighted", "wind_city_weighted", "wind100_mean", "wind100_p3", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean", "solar_mw", "wind_total_mw", "solar_expected_mw", "wind_expected_mw"]
clean_rows = [[None if pd.isna(v) else v for v in r] for r in agg_city[cols_final].itertuples(index=False, name=None)]

with conn:
    conn.executemany(f"INSERT OR REPLACE INTO dam_weather_forecast ({','.join(cols_final)}) VALUES ({','.join(['?']*len(cols_final))})", clean_rows)
conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
print(f"\nГотово! Збережено {len(clean_rows):,} прогнозних записів ECMWF у таблицю dam_weather_forecast.")
print(pd.read_sql_query("SELECT time, Geo_Code, at_solar_weighted, wind100_mean, wind_expected_mw, solar_hub_ghi, solar_expected_mw FROM dam_weather_forecast WHERE created_at = ? AND Geo_Code = 'DE' AND time LIKE '% 12:00:00' ORDER BY time;", conn, params=(run_ts,)).to_string(index=False))
conn.close()
