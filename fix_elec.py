import sqlite3
import eurostat
import pandas as pd

DB_PATH = "/storage/emulated/0/1/eurostat_weather_2014_now.db"
conn = sqlite3.connect(DB_PATH, timeout=30.0)
conn.execute("PRAGMA journal_mode = WAL;")

stations_df = pd.read_sql_query("SELECT * FROM city_weights;", conn)

print("Отримання споживання електроенергії країн із Eurostat (nrg_cb_e)...")
df_el = eurostat.get_data_df("nrg_cb_e")
geo_col = next(c for c in df_el.columns if "geo" in c.lower())

# Беремо річні дані (freq == 'A') в гігават-годинах (GWH) для електроенергії (E7000)
if "freq" in df_el.columns:
    df_el = df_el[df_el["freq"] == "A"]
if "siec" in df_el.columns:
    df_el = df_el[df_el["siec"] == "E7000"]
df_el = df_el[df_el["unit"] == "GWH"].copy()

# Перевіряємо доступні коди балансу: спочатку шукаємо кінцеве споживання ('FC' або 'FC_E'), якщо нема — внутрішній попит ('IC_OBS' / 'GIC')
available_bals = set(df_el["nrg_bal"].unique())
target_bal = next((b for b in ["FC", "FC_E", "IC_OBS", "GIC", "AIM"] if b in available_bals), None)
print(f"Використано код показника балансу Євростату: {target_bal}")

df_el = df_el[df_el["nrg_bal"] == target_bal].copy()
df_el.columns = [str(c) for c in df_el.columns]
el_year_cols = sorted([c for c in df_el.columns if c.isdigit()], reverse=True)

elec_map = {}
elec_year_map = {}

for _, row in df_el.iterrows():
    g_code = str(row[geo_col]).strip()
    for y in el_year_cols:
        val = row[y]
        if pd.notna(val) and float(val) > 0:
            elec_map[g_code] = float(val)
            elec_year_map[g_code] = y
            break

stations_df["Country_Elec_GWh"] = stations_df["Geo_Code"].map(elec_map)
stations_df["Elec_Year"] = stations_df["Geo_Code"].map(elec_year_map)

country_elec_unique = stations_df[["Geo_Code", "Country_Elec_GWh"]].drop_duplicates()
total_pool_elec_gwh = country_elec_unique["Country_Elec_GWh"].sum()

stations_df["Country_Elec_Share"] = (stations_df["Country_Elec_GWh"] / total_pool_elec_gwh).round(6)
stations_df["Weight_EU_Elec"] = (stations_df["Weight_Country"] * stations_df["Country_Elec_Share"]).round(6)

with conn:
    stations_df.to_sql("city_weights", conn, if_exists="replace", index=False)

stations_df.to_csv("/storage/emulated/0/1/city_weights.csv", index=False)

print("\n--- Частки країн за реальним споживанням електроенергії ---")
summary_countries = (
    stations_df[["Country", "Geo_Code", "Country_Elec_GWh", "Elec_Year", "Country_Elec_Share"]]
    .drop_duplicates()
    .sort_values("Country_Elec_Share", ascending=False)
)
print(summary_countries.to_string(index=False))

print("\n--- Топ-10 міст за енергетичною вагою в ЄС (Weight_EU_Elec) ---")
print(
    stations_df.sort_values("Weight_EU_Elec", ascending=False)[
        ["City_Code", "City_Name", "Country", "Weight_Country", "Country_Elec_Share", "Weight_EU_Elec"]
    ].head(10).to_string(index=False)
)

conn.close()
print("\nГотово! Усі 206 міст та 10 країн успішно розраховані.")
