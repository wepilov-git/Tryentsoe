import os
import sqlite3
import requests
import pandas as pd
from datetime import datetime

DB_DIR = "/storage/emulated/0/1"
os.makedirs(DB_DIR, exist_ok=True)
DB_PATH = os.path.join(DB_DIR, "weather_data.db")

CITIES = {
    "Paris": {"lat": 48.8566, "lon": 2.3522},
    "Essen/Cologne": {"lat": 50.9375, "lon": 6.9603}
}

def init_weather_db():
    conn = sqlite3.connect(DB_PATH)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS weather (
            timestamp TEXT,
            city_name TEXT,
            temperature REAL,
            pressure REAL,
            humidity REAL,
            wind_speed REAL,
            clouds REAL,
            PRIMARY KEY (timestamp, city_name)
        )
    """)
    conn.commit()
    conn.close()

def fetch_and_save_weather():
    init_weather_db()
    conn = sqlite3.connect(DB_PATH)
    
    current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("[" + current_time + "] Старт збору метеоданих через Met.no...")
    
    headers = {
        "User-Agent": "TermuxEnergyBot/1.0 (energy.trader.ua@gmail.com)"
    }
    
    for city, coords in CITIES.items():
        lat = round(coords["lat"], 4)
        lon = round(coords["lon"], 4)
        url = f"https://met.no{lat}&lon={lon}"
        
        try:
            response = requests.get(url, headers=headers, timeout=15)
            if response.status_code != 200:
                print(" [Пропущено] " + city + " Статус: " + str(response.status_code))
                continue
                
            data = response.json()
            timeseries = data["properties"]["timeseries"]
            
            records = []
            for item in timeseries[:72]:
                time_str = item["time"].replace("T", " ").replace("Z", "")
                try:
                    dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M:%S")
                except ValueError:
                    dt = datetime.strptime(time_str, "%Y-%m-%d %H:%M")
                    
                formatted_time = dt.strftime("%Y-%m-%d %H:%M:%S")
                instant = item["data"]["instant"]["details"]
                
                records.append((
                    formatted_time,
                    city,
                    instant.get("air_temperature"),
                    instant.get("air_pressure_at_sea_level"),
                    instant.get("relative_humidity"),
                    instant.get("wind_speed"),
                    instant.get("cloud_area_fraction")
                ))
            
            cursor = conn.cursor()
            cursor.executemany("INSERT OR IGNORE INTO weather VALUES (?,?,?,?,?,?,?)", records)
            conn.commit()
            print(" -> Місто " + city + ": успішно завантажено прогнози.")
            
        except Exception as e:
            print(" [Помилка] " + city + ": " + str(e))
            
    conn.close()
    end_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print("[" + end_time + "] Збір погоди завершено.\n")

if __name__ == "__main__":
    fetch_and_save_weather()
