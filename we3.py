from datetime import datetime, timedelta
import meteostat as ms
import numpy as np
import pandas as pd

# Налаштування pandas для повного виведення таблиці в консоль
pd.set_option("display.max_rows", None)
pd.set_option("display.max_columns", None)
pd.set_option("display.width", 1200)

# Координати міст (широта, довгота, висота над рівнем моря)
CITIES = {
    "Париж": ms.Point(48.8566, 2.3522, 35),
    "Відень": ms.Point(48.2082, 16.3738, 171),
    "Рим": ms.Point(41.9028, 12.4964, 21),
}


def calc_wet_bulb(temp_c, rh_percent):
    """Розрахунок температури мокрого термометра (°C) за формулою Stull (2011)."""
    t = temp_c
    rh = rh_percent
    tw = (
        t * np.arctan(0.151977 * np.sqrt(rh + 8.313659))
        + np.arctan(t + rh)
        - np.arctan(rh - 1.676331)
        + 0.00391838 * (rh**1.5) * np.arctan(0.023101 * rh)
        - 4.686035
    )
    return tw.round(1)


def get_meteostat_hourly(cities, start_date, end_date):
    all_data = []

    for city_name, point in cities.items():
        stations = ms.stations.nearby(point, limit=4)

        # Додаємо ms.Parameter.DWPT (точку роси) до стандартного списку параметрів
        params = [
            ms.Parameter.TEMP,
            ms.Parameter.DWPT,
            ms.Parameter.RHUM,
            ms.Parameter.CLDC,
            ms.Parameter.TSUN,
            ms.Parameter.PRCP,
            ms.Parameter.WSPD,
            ms.Parameter.PRES,
        ]
        ts = ms.hourly(stations, start_date, end_date, parameters=params)
        df = ms.interpolate(ts, point).fetch()

        if df is None or df.empty:
            print(
                f"Немає погодинних даних у Meteostat для міста {city_name} за період {start_date.date()} — {end_date.date()}."
            )
            continue

        df = df.reset_index()
        df["Місто"] = city_name

        # Розрахунок температури за мокрим термометром
        if "temp" in df.columns and "rhum" in df.columns:
            df["Мокрий терм. (°C)"] = calc_wet_bulb(df["temp"], df["rhum"])

        time_col = "time" if "time" in df.columns else df.columns

        cols_to_keep = [
            "Місто",
            time_col,
            "temp",
            "Мокрий терм. (°C)",
            "dwpt",
            "rhum",
            "cldc",
            "tsun",
            "prcp",
            "wspd",
            "pres",
        ]
        available_cols = [c for c in cols_to_keep if c in df.columns]
        df = df[available_cols]

        rename_map = {
            time_col: "Дата і час (UTC)",
            "temp": "Темп (°C)",
            "dwpt": "Точка роси (°C)",
            "rhum": "Волог (%)",
            "cldc": "Хмарність (окт.)",
            "tsun": "Сонце (хв/год)",
            "prcp": "Опади (мм)",
            "wspd": "Вітер 10м (км/г)",
            "pres": "Тиск (гПа)",
        }
        df = df.rename(columns=rename_map)

        all_data.append(df)

    if all_data:
        return pd.concat(all_data, ignore_index=True)
    return pd.DataFrame()


if __name__ == "__main__":
    target_day = datetime.now() - timedelta(days=10)
    start = datetime(target_day.year, target_day.month, target_day.day, 0, 0)
    end = datetime(target_day.year, target_day.month, target_day.day, 23, 59)

    print(
        f"Завантаження даних зі станцій Meteostat з {start.strftime('%Y-%m-%d %H:%M')} по {end.strftime('%Y-%m-%d %H:%M')}...\n"
    )
    result_df = get_meteostat_hourly(CITIES, start, end)

    if not result_df.empty:
        print(result_df.to_string(index=False))
        print(f"\nВсього завантажено записів: {len(result_df)}")
    else:
        print("Дані не знайдено.")
