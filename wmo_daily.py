import os
import gc
import time
import sqlite3
from datetime import datetime, timedelta, timezone
import requests
import pandas as pd
import meteostat as ms

# Дозволяємо запити понад 3 роки для станцій, яких ще немає в базі
ms.config.block_large_requests = False

WORK_DIR = "/storage/emulated/0/1"
os.chdir(WORK_DIR)

DB_PATH = os.path.join(WORK_DIR, "eurostat_weather_2014_now.db")

DEFAULT_START = datetime(2014, 1, 1, 0, 0)
NOW_UTC = datetime.now(timezone.utc).replace(tzinfo=None, minute=0, second=0, microsecond=0)
END_DATE = NOW_UTC - timedelta(hours=1)

KEEP_COLS = ["temp", "rhum", "prcp", "wdir", "wspd", "pres", "tsun", "coco"]
FLOAT_COLS = ["temp", "rhum", "prcp", "wdir", "wspd", "pres"]

conn = sqlite3.connect(DB_PATH)
conn.execute("PRAGMA journal_mode = WAL;")
conn.execute("PRAGMA synchronous = NORMAL;")

with conn:
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_wmo_time_unique ON hourly_weather (WMO_Code, time);")

print(f"Оновлення Meteostat + Open-Meteo до: {END_DATE.strftime('%Y-%m-%d %H:%M')} UTC")

# 1. Отримуємо список станцій та кешовані координати напряму з бази
stations_df = pd.read_sql_query("""
    SELECT DISTINCT WMO_Code, Country, City_Code, City_Name, lat, lon
    FROM city_weights 
    WHERE WMO_Code IS NOT NULL;
""", conn)

stations_df["WMO_Code"] = stations_df["WMO_Code"].astype(str).str.strip().str.zfill(5)
stations_df = stations_df.drop_duplicates(subset=["WMO_Code"]).reset_index(drop=True)

missing_coords = stations_df["lat"].isna() | stations_df["lon"].isna()
if missing_coords.any():
    for idx_m in stations_df[missing_coords].index:
        wmo_id = stations_df.at[idx_m, "WMO_Code"]
        try:
            st_info = ms.stations.meta(wmo_id)
            if st_info is not None:
                lat_v, lon_v = round(float(st_info.latitude), 4), round(float(st_info.longitude), 4)
                stations_df.at[idx_m, "lat"] = lat_v
                stations_df.at[idx_m, "lon"] = lon_v
                with conn:
                    conn.execute("UPDATE city_weights SET lat = ?, lon = ? WHERE WMO_Code = ?;", (lat_v, lon_v, wmo_id))
        except Exception:
            pass

print(f"Завантажено станцій із кешу бази: {len(stations_df)} (із координатами: {stations_df['lat'].notna().sum()})")

# --- ЕТАП 1: Meteostat ---
cursor = conn.cursor()
cursor.execute("SELECT WMO_Code, MAX(time) FROM hourly_weather GROUP BY WMO_Code;")
last_times = {}
for wmo_val, max_t in cursor.fetchall():
    if wmo_val and max_t:
        last_times[str(wmo_val).strip().zfill(5)] = pd.to_datetime(max_t)

total_stations = len(stations_df)
total_added = 0

print("\n--- ЕТАП 1: Завантаження фактичної погоди (Meteostat) ---")
for idx, row in stations_df.iterrows():
    wmo_code = row["WMO_Code"]
    last_dt = last_times.get(wmo_code)
    start_dt = (last_dt + timedelta(hours=1)) if last_dt else DEFAULT_START

    if start_dt > END_DATE:
        continue

    df_ms = None
    for attempt in range(2):
        try:
            df_ms = ms.hourly(wmo_code, start_dt, END_DATE).fetch()
            break
        except KeyboardInterrupt:
            raise
        except Exception as e:
            if attempt == 0:
                time.sleep(2)
            else:
                print(f"[{idx+1}/{total_stations}] {wmo_code} пропущено ({str(e)[:60]})")

    if df_ms is None or df_ms.empty:
        continue

    for col in KEEP_COLS:
        if col not in df_ms.columns:
            df_ms[col] = None

    df_ms = df_ms[KEEP_COLS].reset_index()
    df_ms["time"] = pd.to_datetime(df_ms["time"])
    df_ms = df_ms.dropna(subset=["temp"])
    df_ms = df_ms[(df_ms["time"] >= start_dt) & (df_ms["time"] <= END_DATE)].copy()

    if df_ms.empty:
        continue

    df_ms[FLOAT_COLS] = df_ms[FLOAT_COLS].round(1)
    df_ms["solar_rad_wm2"] = None
    df_ms["cloud_cover"] = None
    df_ms["Country"] = row.get("Country", "")
    df_ms["City_Code"] = row.get("City_Code", "")
    df_ms["City_Name"] = row.get("City_Name", "")
    df_ms["WMO_Code"] = wmo_code
    df_ms["Year"] = df_ms["time"].dt.year
    df_ms["time"] = df_ms["time"].dt.strftime("%Y-%m-%d %H:%M:%S")

    cols_order = [
        "time", "temp", "rhum", "prcp", "wdir", "wspd", "pres", "tsun", "coco",
        "solar_rad_wm2", "cloud_cover", "Country", "City_Code", "City_Name", "WMO_Code", "Year"
    ]
    df_ms = df_ms[cols_order]

    clean_rows = [
        [None if pd.isna(v) else v for v in r]
        for r in df_ms.itertuples(index=False, name=None)
    ]

    with conn:
        placeholders = ",".join(["?"] * len(cols_order))
        sql = f"INSERT OR IGNORE INTO hourly_weather ({','.join(cols_order)}) VALUES ({placeholders})"
        conn.executemany(sql, clean_rows)

    added = len(clean_rows)
    total_added += added
    print(f"[{idx+1}/{total_stations}] {row.get('City_Name', wmo_code)} ({wmo_code}): +{added} год.")

    del df_ms, clean_rows
    gc.collect()

print(f"\nЕтап 1 завершено. Додано нових метеозаписів: {total_added:,}")

# --- ЕТАП 2: Open-Meteo ---
print("\n--- ЕТАП 2: Оновлення сонячної радіації та хмарності (Open-Meteo) ---")
check_start = (NOW_UTC - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")
check_end = END_DATE.strftime("%Y-%m-%d %H:%M:%S")

cursor.execute("""
    SELECT DISTINCT WMO_Code 
    FROM hourly_weather 
    WHERE solar_rad_wm2 IS NULL AND time >= ? AND time <= ?;
""", (check_start, check_end))
missing_wmos = {str(wmo_val).strip().zfill(5) for (wmo_val,) in cursor.fetchall() if wmo_val}

target_stations = stations_df[stations_df["WMO_Code"].isin(missing_wmos)].dropna(subset=["lat", "lon"]).reset_index(drop=True)
print(f"Станцій для оновлення Open-Meteo за останні 14 днів: {len(target_stations)}")

BATCH_SIZE = 15
total_om_updated = 0
om_url = "https://" + "api.open-meteo.com" + "/v1/forecast"
headers = {
    "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36",
    "Accept": "application/json"
}

for i in range(0, len(target_stations), BATCH_SIZE):
    batch = target_stations.iloc[i:i + BATCH_SIZE]
    lats_str = ",".join(batch["lat"].round(4).astype(str))
    lons_str = ",".join(batch["lon"].round(4).astype(str))

    params = {
        "latitude": lats_str,
        "longitude": lons_str,
        "hourly": "shortwave_radiation,cloud_cover,precipitation",
        "past_days": 14,
        "forecast_days": 1,
        "timezone": "UTC"
    }

    for attempt in range(4):
        try:
            r = requests.get(om_url, params=params, headers=headers, timeout=45)
            if r.status_code == 200:
                payload = r.json()
                if isinstance(payload, dict):
                    payload = [payload]

                updates = []
                for idx_b, item in enumerate(payload):
                    wmo_code = batch.iloc[idx_b]["WMO_Code"]
                    hourly = item.get("hourly", {})
                    times = hourly.get("time", [])
                    rads = hourly.get("shortwave_radiation", [])
                    clouds = hourly.get("cloud_cover", [])
                    prcps = hourly.get("precipitation", [])

                    for t_iso, rad, cld, prc in zip(times, rads, clouds, prcps):
                        t_sql = t_iso.replace("T", " ") + ":00"
                        if check_start <= t_sql <= check_end and rad is not None:
                            updates.append((
                                round(float(rad), 1),
                                round(float(cld), 1) if cld is not None else None,
                                round(float(prc), 1) if prc is not None else None,
                                wmo_code,
                                t_sql
                            ))

                if updates:
                    with conn:
                        conn.executemany("""
                            UPDATE hourly_weather
                            SET solar_rad_wm2 = ?,
                                cloud_cover = COALESCE(cloud_cover, ?),
                                prcp = COALESCE(prcp, ?)
                            WHERE WMO_Code = ? AND time = ? AND solar_rad_wm2 IS NULL;
                        """, updates)
                    total_om_updated += len(updates)
                print(f"  Батч {i // BATCH_SIZE + 1}: оброблено {len(batch)} станцій ({len(updates)} годинних значень)")
                break
            elif r.status_code == 429:
                print("  Ліміт запитів Open-Meteo (429). Пауза 60 сек...")
                time.sleep(60)
            else:
                print(f"  Помилка HTTP {r.status_code}: {r.text[:100]}")
                time.sleep(5)
        except Exception as e:
            print(f"  Помилка з'єднання: {e}")
            time.sleep(5)

    time.sleep(1.5)

# --- ЕТАП 3: Оновлення хабів ВДЕ (res_hubs_weather) ---
print("\n--- ЕТАП 3: Оновлення вітрових та сонячних хабів (res_hubs_weather) ---")
hubs_df = pd.read_sql_query("SELECT Hub_ID, Country, Geo_Code, Hub_Type, lat, lon FROM res_hubs;", conn)
total_hubs_added = 0

if not hubs_df.empty:
    lats_h = ",".join(hubs_df["lat"].round(4).astype(str))
    lons_h = ",".join(hubs_df["lon"].round(4).astype(str))
    params_h = {
        "latitude": lats_h,
        "longitude": lons_h,
        "hourly": "wind_speed_100m,wind_direction_100m,shortwave_radiation,direct_normal_irradiance,temperature_2m,cloud_cover",
        "wind_speed_unit": "ms",
        "past_days": 14,
        "forecast_days": 1,
        "timezone": "UTC"
    }
    end_str_h = END_DATE.strftime("%Y-%m-%d %H:%M:%S")
    for attempt in range(4):
        try:
            r = requests.get(om_url, params=params_h, headers={"User-Agent": "Mozilla/5.0"}, timeout=45)
            body = r.text.strip()
            if r.status_code == 200 and (body.startswith("{") or body.startswith("[")):
                payload = r.json()
                if isinstance(payload, dict):
                    payload = [payload]
                hub_rows = []
                for idx_h, item in enumerate(payload):
                    h_meta = hubs_df.iloc[idx_h]
                    hourly = item.get("hourly", {})
                    times = hourly.get("time", [])
                    w100 = hourly.get("wind_speed_100m", [])
                    wd100 = hourly.get("wind_direction_100m", [])
                    srad = hourly.get("shortwave_radiation", [])
                    drad = hourly.get("direct_normal_irradiance", [])
                    temps = hourly.get("temperature_2m", [])
                    clouds = hourly.get("cloud_cover", [])

                    for t_iso, w, wd, sr, dr, tm, cl in zip(times, w100, wd100, srad, drad, temps, clouds):
                        t_sql = t_iso.replace("T", " ") + ":00"
                        if t_sql <= end_str_h and (w is not None or sr is not None):
                            hub_rows.append((
                                t_sql,
                                round(float(w), 2) if w is not None else None,
                                round(float(wd), 0) if wd is not None else None,
                                round(float(sr), 1) if sr is not None else None,
                                round(float(dr), 1) if dr is not None else None,
                                round(float(tm), 1) if tm is not None else None,
                                round(float(cl), 1) if cl is not None else None,
                                h_meta["Hub_ID"],
                                h_meta["Country"],
                                h_meta["Geo_Code"],
                                h_meta["Hub_Type"],
                                int(t_iso[:4])
                            ))
                if hub_rows:
                    with conn:
                        conn.executemany("""
                            INSERT OR IGNORE INTO res_hubs_weather 
                            (time, wind_100m, wind_dir_100m, solar_rad_wm2, direct_rad_wm2, temp, cloud_cover, Hub_ID, Country, Geo_Code, Hub_Type, Year)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """, hub_rows)
                    total_hubs_added = len(hub_rows)
                print(f"  Оновлено 36 хабів ВДЕ (перевірено/додано {total_hubs_added:,} годинних записів)")
                break
            elif r.status_code == 429:
                print("  Ліміт Open-Meteo (429). Пауза 60 сек...")
                time.sleep(60)
            else:
                print(f"  Помилка HTTP {r.status_code}: {body[:80]}")
                time.sleep(5)
        except Exception as e:
            print(f"  Помилка з'єднання: {e}")
            time.sleep(5)

# --- ЕТАП 4: Перерахунок агрегованого кешу dam_weather_cache за останні 14 днів ---
print("\n--- ЕТАП 4: Оновлення агрегованого кешу dam_weather_cache (останні 14 днів) ---")
import numpy as np

cache_start_str = (NOW_UTC - timedelta(days=14)).strftime("%Y-%m-%d %H:%M:%S")

weights_df = pd.read_sql_query("""
    SELECT DISTINCT WMO_Code, Geo_Code, Country, Weight_Country
    FROM city_weights
    WHERE WMO_Code IS NOT NULL AND Geo_Code IS NOT NULL;
""", conn)
weights_df["WMO_Code"] = weights_df["WMO_Code"].astype(str).str.strip().str.zfill(5)
weights_df["w_norm"] = weights_df["Weight_Country"] / weights_df.groupby("Geo_Code")["Weight_Country"].transform("sum")
geo_to_country = dict(zip(weights_df["Geo_Code"], weights_df["Country"]))

hubs_meta = pd.read_sql_query("SELECT Hub_ID, Geo_Code, Hub_Type, Weight_Hub FROM res_hubs;", conn)
hubs_meta["Hub_Group"] = np.where(hubs_meta["Hub_Type"].str.startswith("WIND"), "WIND", "SOLAR")
hubs_meta["hw_norm"] = hubs_meta["Weight_Hub"] / hubs_meta.groupby(["Geo_Code", "Hub_Group"])["Weight_Hub"].transform("sum")

cap_df = pd.read_sql_query("SELECT Geo_Code, Year, solar_mw, wind_total_mw FROM entsoe_installed_capacity;", conn)

df_city = pd.read_sql_query("""
    SELECT time, WMO_Code, temp, rhum, wspd, solar_rad_wm2, Year
    FROM hourly_weather
    WHERE time >= ?;
""", conn, params=(cache_start_str,))

if not df_city.empty:
    df_city["WMO_Code"] = df_city["WMO_Code"].astype(str).str.strip().str.zfill(5)
    df_city = df_city.merge(weights_df[["WMO_Code", "Geo_Code", "w_norm"]], on="WMO_Code", how="inner")

    temp = pd.to_numeric(df_city["temp"], errors="coerce").fillna(12.0).to_numpy(dtype=np.float32)
    rhum = pd.to_numeric(df_city["rhum"], errors="coerce").fillna(70.0).to_numpy(dtype=np.float32)
    wspd_ms = (pd.to_numeric(df_city["wspd"], errors="coerce").fillna(10.0).to_numpy(dtype=np.float32)) / 3.6
    srad = pd.to_numeric(df_city["solar_rad_wm2"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float32)
    w = df_city["w_norm"].to_numpy(dtype=np.float32)

    e_vapor = (rhum / 100.0) * 6.105 * np.exp((17.27 * temp) / (237.7 + temp))
    at = temp + 0.33 * e_vapor - 0.70 * wspd_ms - 4.00
    at_solar = at + 0.008 * srad

    df_city["w_temp"] = temp * w
    df_city["w_at"] = at * w
    df_city["w_at_solar"] = at_solar * w
    df_city["w_solar"] = srad * w
    df_city["w_wind"] = wspd_ms * w

    agg_city = df_city.groupby(["time", "Geo_Code", "Year"], as_index=False).agg(
        temp_weighted=("w_temp", "sum"),
        at_weighted=("w_at", "sum"),
        at_solar_weighted=("w_at_solar", "sum"),
        solar_city_weighted=("w_solar", "sum"),
        wind_city_weighted=("w_wind", "sum"),
    )
    agg_city["hdd_18"] = np.maximum(0.0, 18.0 - agg_city["at_weighted"])
    agg_city["cdd_21"] = np.maximum(0.0, agg_city["at_weighted"] - 21.0)

    df_hubs = pd.read_sql_query("""
        SELECT time, Hub_ID, wind_100m, solar_rad_wm2, direct_rad_wm2, cloud_cover
        FROM res_hubs_weather
        WHERE time >= ?;
    """, conn, params=(cache_start_str,))

    if not df_hubs.empty:
        df_hubs = df_hubs.merge(hubs_meta[["Hub_ID", "Geo_Code", "Hub_Group", "hw_norm"]], on="Hub_ID", how="inner")

        df_w = df_hubs[df_hubs["Hub_Group"] == "WIND"].copy()
        if not df_w.empty:
            w100 = pd.to_numeric(df_w["wind_100m"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float32)
            hw = df_w["hw_norm"].to_numpy(dtype=np.float32)
            w_eff = np.where(w100 > 25.0, 0.0, np.minimum(w100, 13.5))
            df_w["w_mean"] = w100 * hw
            df_w["w_p3"] = ((w_eff ** 3) / (13.5 ** 3)) * hw
            agg_w = df_w.groupby(["time", "Geo_Code"], as_index=False).agg(
                wind100_mean=("w_mean", "sum"),
                wind100_p3=("w_p3", "sum"),
            )
            agg_city = agg_city.merge(agg_w, on=["time", "Geo_Code"], how="left")
        else:
            agg_city["wind100_mean"] = None
            agg_city["wind100_p3"] = None

        df_s = df_hubs[df_hubs["Hub_Group"] == "SOLAR"].copy()
        if not df_s.empty:
            hs = df_s["hw_norm"].to_numpy(dtype=np.float32)
            df_s["s_ghi"] = pd.to_numeric(df_s["solar_rad_wm2"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float32) * hs
            df_s["s_dni"] = pd.to_numeric(df_s["direct_rad_wm2"], errors="coerce").fillna(0.0).to_numpy(dtype=np.float32) * hs
            df_s["s_cld"] = pd.to_numeric(df_s["cloud_cover"], errors="coerce").fillna(50.0).to_numpy(dtype=np.float32) * hs
            agg_s = df_s.groupby(["time", "Geo_Code"], as_index=False).agg(
                solar_hub_ghi=("s_ghi", "sum"),
                solar_hub_dni=("s_dni", "sum"),
                cloud_hub_mean=("s_cld", "sum"),
            )
            agg_city = agg_city.merge(agg_s, on=["time", "Geo_Code"], how="left")
        else:
            agg_city["solar_hub_ghi"] = None
            agg_city["solar_hub_dni"] = None
            agg_city["cloud_hub_mean"] = None
    else:
        for col in ["wind100_mean", "wind100_p3", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean"]:
            agg_city[col] = None

    agg_city["Country"] = agg_city["Geo_Code"].map(geo_to_country)
    agg_city = agg_city.merge(cap_df, on=["Geo_Code", "Year"], how="left")
    ghi_eff = agg_city["solar_hub_ghi"].fillna(agg_city["solar_city_weighted"]).fillna(0.0)
    agg_city["solar_expected_mw"] = ((ghi_eff / 1000.0) * agg_city["solar_mw"].fillna(0.0)).round(1)
    agg_city["wind_expected_mw"] = (agg_city["wind100_p3"].fillna(0.0) * agg_city["wind_total_mw"].fillna(0.0)).round(1)

    for c in ["temp_weighted", "at_weighted", "at_solar_weighted", "hdd_18", "cdd_21", "wind_city_weighted", "wind100_mean"]:
        agg_city[c] = pd.to_numeric(agg_city[c], errors="coerce").round(2)
    agg_city["wind100_p3"] = pd.to_numeric(agg_city["wind100_p3"], errors="coerce").round(4)
    for c in ["solar_city_weighted", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean"]:
        agg_city[c] = pd.to_numeric(agg_city[c], errors="coerce").round(1)

    cols_final = [
        "time", "Geo_Code", "Country", "Year",
        "temp_weighted", "at_weighted", "at_solar_weighted", "hdd_18", "cdd_21",
        "solar_city_weighted", "wind_city_weighted",
        "wind100_mean", "wind100_p3", "solar_hub_ghi", "solar_hub_dni", "cloud_hub_mean",
        "solar_mw", "wind_total_mw", "solar_expected_mw", "wind_expected_mw"
    ]
    agg_city = agg_city[cols_final]
    clean_rows = [[None if pd.isna(v) else v for v in r] for r in agg_city.itertuples(index=False, name=None)]

    with conn:
        placeholders = ",".join(["?"] * len(cols_final))
        sql = f"INSERT OR REPLACE INTO dam_weather_cache ({','.join(cols_final)}) VALUES ({placeholders})"
        conn.executemany(sql, clean_rows)

    print(f"  Оновлено {len(clean_rows):,} рядків у dam_weather_cache (до {agg_city['time'].max()})")

conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
size_mb = os.path.getsize(DB_PATH) / (1024 * 1024)
print(f"\nГотово! Додано погоди: {total_added:,} | Оновлено Open-Meteo: {total_om_updated:,} | Розмір бази: {size_mb:.1f} МБ")
conn.close()
