from datetime import datetime, timedelta, timezone
import gc
import os
import sqlite3
import time
import meteostat as ms
ms.config.block_large_requests = False
import pandas as pd
import requests

WORK_DIR = "/storage/emulated/0/1"
os.makedirs(WORK_DIR, exist_ok=True)
os.chdir(WORK_DIR)

STATIONS_FILE = os.path.join(WORK_DIR, "wmo_stations_eurostat.csv")
DB_PATH = os.path.join(WORK_DIR, "eurostat_weather_2014_now.db")

START_YEAR = 2014
END_DATE = (
    datetime.now(timezone.utc)
    .replace(tzinfo=None, hour=23, minute=0, second=0, microsecond=0)
    - timedelta(days=2)
)
END_YEAR = END_DATE.year

KEEP_COLS = ["temp", "rhum", "prcp", "wdir", "wspd", "pres", "tsun", "coco"]

conn = sqlite3.connect(DB_PATH)
conn.execute("PRAGMA journal_mode = WAL;")
conn.execute("PRAGMA synchronous = NORMAL;")

print(f"Діапазон: {START_YEAR} — {END_DATE.strftime('%Y-%m-%d')} | База: {DB_PATH}")

# --- Крок 2: Зчитування CSV з точними назвами колонок (WMO_ID, City) ---
stations_df = pd.read_csv(STATIONS_FILE, dtype={"WMO_ID": str}, encoding="utf-8-sig")
stations_df = stations_df.rename(columns={
    "WMO_ID": "WMO_Code",
    "City": "City_Name"
})
stations_df["WMO_Code"] = stations_df["WMO_Code"].str.strip().str.zfill(5)

print("Отримання координат станцій із бібліотеки Meteostat...")
lats, lons = [], []

for code in stations_df["WMO_Code"]:
    try:
        st_info = ms.stations.meta(code)
        if st_info is not None:
            lats.append(st_info.latitude)
            lons.append(st_info.longitude)
        else:
            lats.append(None)
            lons.append(None)
    except Exception:
        lats.append(None)
        lons.append(None)

stations_df["lat"] = lats
stations_df["lon"] = lons
stations_df.to_sql("stations", conn, if_exists="replace", index=False)

with conn:
    conn.execute("""
        CREATE TABLE IF NOT EXISTS download_log (
            WMO_Code TEXT,
            Year INTEGER,
            rows_count INTEGER,
            PRIMARY KEY (WMO_Code, Year)
        );
    """)

print(f"Координати знайдено для {stations_df['lat'].notna().sum()} із {len(stations_df)} станцій.")

# --- Крок 3: Функція завантаження 1 року сонячної радіації (NASA POWER) ---
def fetch_nasa_solar_year(lat, lon, y_start, y_end):
    if pd.isna(lat) or pd.isna(lon):
        return pd.DataFrame(columns=["time", "solar_rad_wm2"])

    url = "https://nasa.gov"
    params = {
        "parameters": "ALLSKY_SFC_SW_DWN",
        "community": "RE",
        "longitude": round(float(lon), 4),
        "latitude": round(float(lat), 4),
        "start": y_start.strftime("%Y%m%d"),
        "end": y_end.strftime("%Y%m%d"),
        "format": "JSON",
        "time-standard": "UTC",
    }

    for attempt in range(3):
        try:
            r = requests.get(url, params=params, timeout=30)
            if r.status_code == 200:
                data = r.json()["properties"]["parameter"]["ALLSKY_SFC_SW_DWN"]
                df_y = pd.DataFrame(list(data.items()), columns=["time_str", "solar_rad_wm2"])
                df_y["time"] = pd.to_datetime(df_y["time_str"], format="%Y%m%d%H")
                df_y.loc[df_y["solar_rad_wm2"] < 0, "solar_rad_wm2"] = None
                df_y["solar_rad_wm2"] = df_y["solar_rad_wm2"].round(1)
                return df_y[["time", "solar_rad_wm2"]]
            elif r.status_code == 429:
                time.sleep(5)
        except Exception:
            time.sleep(2)

    return pd.DataFrame(columns=["time", "solar_rad_wm2"])

# --- Крок 4: Цикл завантаження "Станція -> Рік" ---
cursor = conn.cursor()
cursor.execute("SELECT WMO_Code, Year FROM download_log;")
completed_pairs = {(str(r[0]), int(r[1])) for r in cursor.fetchall()}

total_blocks = len(stations_df) * (END_YEAR - START_YEAR + 1)
print(f"Вже завантажено річних блоків: {len(completed_pairs)} із {total_blocks}")

total_stations = len(stations_df)

for idx, row in stations_df.iterrows():
    wmo_code = str(row["WMO_Code"]).strip()
    country = row["Country"]
    city_code = row["City_Code"]
    city_name = row["City_Name"]
    lat, lon = row["lat"], row["lon"]

    missing_years = [
        y for y in range(START_YEAR, END_YEAR + 1)
        if (wmo_code, y) not in completed_pairs
    ]
    if not missing_years:
        continue

    print(f"\n[{idx + 1}/{total_stations}] {city_name} ({country}, {wmo_code}) — залишилось років: {len(missing_years)}")

    try:
        df_ms_full = ms.hourly(wmo_code, datetime(START_YEAR, 1, 1), END_DATE).fetch()
    except Exception as e:
        print(f"  Помилка Meteostat для {wmo_code}: {e}")
        time.sleep(2)
        continue

    if df_ms_full is None or df_ms_full.empty:
        print(f"  Немає даних у Meteostat для {wmo_code}")
        with conn:
            for y in missing_years:
                conn.execute("INSERT OR IGNORE INTO download_log VALUES (?, ?, 0)", (wmo_code, y))
                completed_pairs.add((wmo_code, y))
        continue

    for col in KEEP_COLS:
        if col not in df_ms_full.columns:
            df_ms_full[col] = None
    df_ms_full = df_ms_full[KEEP_COLS].reset_index()
    df_ms_full["time"] = pd.to_datetime(df_ms_full["time"])

    for year in missing_years:
        y_start = datetime(year, 1, 1, 0, 0)
        y_end = (
            datetime(year, 12, 31, 23, 59)
            if year < END_YEAR
            else END_DATE.replace(hour=23, minute=59)
        )

        df_year = df_ms_full[
            (df_ms_full["time"] >= y_start) & (df_ms_full["time"] <= y_end)
        ].copy()

        if df_year.empty:
            with conn:
                conn.execute("INSERT OR IGNORE INTO download_log VALUES (?, ?, 0)", (wmo_code, year))
                completed_pairs.add((wmo_code, year))
            continue

        float_cols = ["temp", "rhum", "prcp", "wdir", "wspd", "pres"]
        df_year[float_cols] = df_year[float_cols].round(1)

        df_solar_y = fetch_nasa_solar_year(lat, lon, y_start, y_end)

        if not df_solar_y.empty:
            df_year = pd.merge(df_year, df_solar_y, on="time", how="left")
        else:
            df_year["solar_rad_wm2"] = None

        df_year["Country"] = country
        df_year["City_Code"] = city_code
        df_year["City_Name"] = city_name
        df_year["WMO_Code"] = wmo_code
        df_year["Year"] = year

        with conn:
            df_year.to_sql("hourly_weather", conn, if_exists="append", index=False)
            conn.execute(
                "INSERT OR IGNORE INTO download_log VALUES (?, ?, ?)",
                (wmo_code, year, len(df_year))
            )

        completed_pairs.add((wmo_code, year))
        print(f"  {year}: +{len(df_year)} год.", end=" | ", flush=True)
        time.sleep(0.2)

    del df_ms_full
    gc.collect()

print("\n\nСтворення індексів у SQLite (зачекайте 1-2 хвилини)...")
with conn:
    conn.execute("CREATE INDEX IF NOT EXISTS idx_country_year ON hourly_weather (Country, Year);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_wmo_time ON hourly_weather (WMO_Code, time);")

conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")

size_mb = os.path.getsize(DB_PATH) / (1024 * 1024)
total_rows = pd.read_sql_query("SELECT COUNT(*) as cnt FROM hourly_weather;", conn)["cnt"][0]
print(f"ГОТОВО! Розмір бази: {size_mb:.1f} МБ | Всього записів: {total_rows:,}")

conn.close()
