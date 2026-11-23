import os
from entsoe import EntsoePandasClient
from entsoe.mappings import Area
import meteostat as ms
import pandas as pd

# Налаштування повного відображення таблиць у консолі
pd.set_option("display.max_columns", None)
pd.set_option("display.max_rows", None)
pd.set_option("display.width", 1500)

# Переходимо в робочу директорію
if os.path.exists("/storage/emulated/0/1"):
    os.chdir("/storage/emulated/0/1")

# 1. API-ключ ENTSO-E
API_KEY = "71dbea05-02be-4d8d-9adf-95d5b7df8a17"
client = EntsoePandasClient(api_key=API_KEY)

# 2. Задаємо часовий інтервал (листопад 2026)
start = pd.Timestamp("2026-11-01", tz="Europe/Berlin")
end = pd.Timestamp("2026-11-08", tz="Europe/Berlin")

# 3. Розподіл TSO / країн по трьох кліматичних зонах
climatic_zones = {
    "Mediterranean": {
        "Spain": Area.ES,
        "Italy": Area.IT,
        "Greece": Area.GR,
        "Slovenia": Area.SI,
        "Croatia": Area.HR,
        "Albania": Area.AL,
        "Portugal": Area.PT,
    },
    "Atlantic": {
        "Amprion": Area.DE_AMPRION,
        "TenneT": Area.DE_TENNET,
        "TransnetBW": Area.DE_TRANSNET,
        "France": Area.FR,
        "Netherlands": Area.NL,
        "Belgium": Area.BE,
        "Ireland": Area.IE,
        "Austria": Area.AT,
        "Switzerland": Area.CH,
        "Denmark": Area.DK,
        "Norway": Area.NO,
        "Sweden": Area.SE,
    },
    "Eastern": {
        "50Hertz": Area.DE_50HZ,
        "Poland": Area.PL,
        "Hungary": Area.HU,
        "Romania": Area.RO,
        "Bulgaria": Area.BG,
        "Estonia": Area.EE,
        "Latvia": Area.LV,
        "Lithuania": Area.LT,
        "CzechRepublic": Area.CZ,
        "Slovakia": Area.SK,
        "Finland": Area.FI,
    },
}

# 4. Пряма прив'язка кліматичних зон до міст для Meteostat
ZONE_CITIES = {
    "Mediterranean": {"city": "Rome", "point": ms.Point(41.9028, 12.4964, 21)},
    "Atlantic": {"city": "Paris", "point": ms.Point(48.8566, 2.3522, 35)},
    "Eastern": {"city": "Vienna", "point": ms.Point(48.2082, 16.3738, 171)},
}


def fetch_zone_weather_hourly(zone_cities, start_ts, end_ts):
    """Вивантажує погодинну температуру і вологість з Meteostat 2.0 із прив'язкою до зон."""
    start_utc = start_ts.tz_convert("UTC").tz_localize(None)
    end_utc = end_ts.tz_convert("UTC").tz_localize(None)

    weather_dfs = []
    params = [ms.Parameter.TEMP, ms.Parameter.RHUM]

    for zone_name, info in zone_cities.items():
        city_name = info["city"]
        point = info["point"]
        print(
            f"Вивантаження погоди (Meteostat) для зони {zone_name} ({city_name})..."
        )

        stations = ms.stations.nearby(point, limit=4)
        ts = ms.hourly(stations, start_utc, end_utc, parameters=params)
        df = ms.interpolate(ts, point).fetch()

        if df is None or df.empty:
            print(
                f"Попередження: Немає даних погоди для {zone_name} ({city_name})"
            )
            continue

        if df.index.tz is None:
            df.index = df.index.tz_localize("UTC").tz_convert("Europe/Berlin")
        else:
            df.index = df.index.tz_convert("Europe/Berlin")

        city_df = pd.DataFrame(index=df.index)
        if "temp" in df.columns:
            city_df[f"{zone_name}_{city_name}_Temp_C"] = df["temp"].round(1)
        if "rhum" in df.columns:
            city_df[f"{zone_name}_{city_name}_RH_%"] = df["rhum"].round(0)

        weather_dfs.append(city_df)

    if weather_dfs:
        return pd.concat(weather_dfs, axis=1)
    return pd.DataFrame()


# 5. Збираємо дані навантаження ENTSO-E по зонах і зводимо до погодинних (середнє за годину)
zone_dataframes = {}

for zone_name, tso_zones in climatic_zones.items():
    print(f"\n--- Вивантаження навантаження для зони: {zone_name} ---")
    all_data_zone = {}

    for tso_name, zone in tso_zones.items():
        print(f"Вивантаження {tso_name}...")
        try:
            res = client.query_load(zone, start=start, end=end)
            if res is not None and not res.empty:
                if isinstance(res, pd.Series):
                    res = res.to_frame(name=tso_name)
                else:
                    res.columns = [f"{tso_name}_{col}" for col in res.columns]

                # Зводимо 15-хвилинні інтервали у середньогодинне навантаження (MW)
                res = res.resample("1h").mean()
                all_data_zone[tso_name] = res
            else:
                print(f"Попередження: Порожня відповідь для {tso_name}")
        except Exception as e:
            print(f"Помилка при вивантаженні {tso_name}: {e}")

    if all_data_zone:
        df_zone = pd.concat(all_data_zone.values(), axis=1)
        df_zone = df_zone.ffill().bfill()
        zone_dataframes[zone_name] = df_zone

# 6. Збираємо погодні дані по прив'язаних містах
print("\n--- Вивантаження метеоданих ---")
df_weather = fetch_zone_weather_hourly(ZONE_CITIES, start, end)

# 7. Формуємо спільну погодинну таблицю, згруповану по кліматичних зонах
if zone_dataframes:
    combined_df = pd.DataFrame()

    for zone_name, info in ZONE_CITIES.items():
        city_name = info["city"]

        # Навантаження зони (MW)
        if zone_name in zone_dataframes:
            combined_df[f"{zone_name}_Load_MW"] = (
                zone_dataframes[zone_name].sum(axis=1).round(1)
            )

        # Температура та вологість прив'язаного міста
        temp_col = f"{zone_name}_{city_name}_Temp_C"
        rh_col = f"{zone_name}_{city_name}_RH_%"

        if temp_col in df_weather.columns:
            combined_df[temp_col] = df_weather[temp_col]
        if rh_col in df_weather.columns:
            combined_df[rh_col] = df_weather[rh_col]

    # Додаємо загальне сумарне навантаження по всіх трьох зонах
    load_cols = [c for c in combined_df.columns if c.endswith("_Load_MW")]
    combined_df["TOTAL_Load_MW"] = combined_df[load_cols].sum(axis=1).round(1)

    combined_df = combined_df.ffill().bfill()

    print("\n" + "=" * 95)
    print(
        " ПОГОДИННА ТАБЛИЦЯ ПО ЗОНАХ: НАВАНТАЖЕННЯ (MW), ТЕМПЕРАТУРА (°C) ТА ВОЛОГІСТЬ (%)"
    )
    print("=" * 95)
    print(combined_df)
else:
    print("\nНе вдалося отримати дані навантаження від ENTSO-E.")
