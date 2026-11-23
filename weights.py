import sqlite3
import eurostat
import pandas as pd

DB_PATH = "/storage/emulated/0/1/eurostat_weather_2014_now.db"
conn = sqlite3.connect(DB_PATH, timeout=30.0)
conn.execute("PRAGMA journal_mode = WAL;")

stations_df = pd.read_sql_query("SELECT City_Code, City_Name, Country, WMO_Code FROM stations;", conn)

# 1. Завантаження населення міст через бібліотеку eurostat (urb_cpop1)
print("1/2. Обробка населення міст із Eurostat (urb_cpop1)...")
df_pop = eurostat.get_data_df("urb_cpop1")

# Знаходимо точну назву колонки міст без індексування списку
city_col = next(c for c in df_pop.columns if "cities" in c.lower())
df_pop = df_pop[df_pop["indic_ur"] == "DE1001V"].copy()

year_cols = sorted([str(c) for c in df_pop.columns if str(c).isdigit()], reverse=True)
df_pop.columns = [str(c) for c in df_pop.columns]

pop_map = {}
year_map = {}

for _, row in df_pop.iterrows():
    c_code = str(row[city_col]).strip()
    for y in year_cols:
        val = row[y]
        if pd.notna(val):
            pop_map[c_code] = float(val)
            year_map[c_code] = y
            break

# Функція пошуку населення: спочатку точний код (напр. BE001C), якщо нема — варіант greater city (BE001C1)
def get_pop_info(code):
    c = str(code).strip()
    if c in pop_map:
        return pop_map[c], year_map[c]
    if (c + "1") in pop_map:
        return pop_map[c + "1"], year_map[c + "1"]
    return None, None

pop_results = [get_pop_info(c) for c in stations_df["City_Code"]]
stations_df["Population"] = [r[0] for r in pop_results]
stations_df["Pop_Year"] = [r[1] for r in pop_results]

country_totals = stations_df.groupby("Country")["Population"].transform("sum")
stations_df["Weight_Country"] = (stations_df["Population"] / country_totals).round(6)

# 2. Завантаження споживання електроенергії країн (nrg_cb_e)
print("2/2. Обробка споживання електроенергії країн (nrg_cb_e)...")
stations_df["Geo_Code"] = stations_df["City_Code"].str[:2]

df_el = eurostat.get_data_df("nrg_cb_e")
geo_col = next(c for c in df_el.columns if "geo" in c.lower())

df_el = df_el[
    (df_el["nrg_bal"] == "FC_E") &
    (df_el["siec"] == "E7000") &
    (df_el["unit"] == "GWH")
].copy()

df_el.columns = [str(c) for c in df_el.columns]
el_year_cols = sorted([c for c in df_el.columns if c.isdigit()], reverse=True)

elec_map = {}
elec_year_map = {}

for _, row in df_el.iterrows():
    g_code = str(row[geo_col]).strip()
    for y in el_year_cols:
        val = row[y]
        if pd.notna(val):
            elec_map[g_code] = float(val)
            elec_year_map[g_code] = y
            break

stations_df["Country_Elec_GWh"] = stations_df["Geo_Code"].map(elec_map)
stations_df["Elec_Year"] = stations_df["Geo_Code"].map(elec_year_map)

country_elec_unique = stations_df[["Geo_Code", "Country_Elec_GWh"]].drop_duplicates()
total_pool_elec_gwh = country_elec_unique["Country_Elec_GWh"].sum()

stations_df["Country_Elec_Share"] = (stations_df["Country_Elec_GWh"] / total_pool_elec_gwh).round(6)
stations_df["Weight_EU_Elec"] = (stations_df["Weight_Country"] * stations_df["Country_Elec_Share"]).round(6)

eu_pop_total = stations_df["Population"].sum()
stations_df["Weight_EU_Pop"] = (stations_df["Population"] / eu_pop_total).round(6)

with conn:
    stations_df.to_sql("city_weights", conn, if_exists="replace", index=False)

stations_df.to_csv("/storage/emulated/0/1/city_weights.csv", index=False)

missing_count = stations_df["Population"].isna().sum()
print(f"\nНаселення знайдено для {len(stations_df) - missing_count} із {len(stations_df)} міст.")
if missing_count > 0:
    print("Міста без даних про населення:")
    print(stations_df[stations_df["Population"].isna()][["City_Code", "City_Name", "Country"]].to_string(index=False))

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
print("\nГотово! Таблиця 'city_weights' успішно збережена в базу даних.")
