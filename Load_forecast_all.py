import os
import sqlite3
import time
import pandas as pd
from entsoe import EntsoePandasClient

# Перехід у робочу папку
os.chdir("/storage/emulated/0/1")

TOKEN =  '71dbea05-02be-4d8d-9adf-95d5b7df8a17'
client = EntsoePandasClient(api_key=TOKEN)

# Список країн в один рядок
countries = ["AL", "AT", "BA", "BE", "BG", "CH", "CY", "CZ", "DE", "DK", "EE", "ES", "FI", "FR", "GR", "HR", "HU", "IE", "IT", "LT", "LU", "LV", "ME", "MK", "NL", "NO", "PL", "PT", "RO", "RS", "SE", "SI", "SK"]

now = pd.Timestamp.now(tz="Europe/Brussels")
start = (now - pd.Timedelta(days=1)).floor("h")
end = now.ceil("h")

conn = sqlite3.connect("entsoe_data.db")
cursor = conn.cursor()
cursor.execute("""
    CREATE TABLE IF NOT EXISTS load_data (
        timestamp TEXT, country TEXT, type TEXT, value REAL, PRIMARY KEY(timestamp, country, type)
    )
""")
conn.commit()

print("Завантаження поточних даних по всій Європі...")
for c in countries:
    success = False
    retries = 3

    for attempt in range(1, retries + 1):
        try:
            df_both = client.query_load_and_forecast(c, start=start, end=end)

            for ts, row in df_both.iterrows():
                ts_str = ts.strftime("%Y-%m-%d %H:%M")

                if pd.notna(row.get("Actual Load")):
                    cursor.execute(
                        "INSERT OR IGNORE INTO load_data VALUES (?, ?, ?, ?)",
                        (ts_str, c, "Actual", float(row["Actual Load"])),
                    )

                if pd.notna(row.get("Day-ahead Forecast")):
                    cursor.execute(
                        "INSERT OR IGNORE INTO load_data VALUES (?, ?, ?, ?)",
                        (ts_str, c, "Forecast", float(row["Day-ahead Forecast"])),
                    )
            conn.commit()
            success = True
            break

        except Exception as e:
            if attempt < retries:
                time.sleep(2)

    if not success:
        print(f"❌ Не вдалося завантажити дані для країни {c}")

df = pd.read_sql_query(
    "SELECT * FROM load_data WHERE timestamp >= datetime('now', '-1 day')", conn
)
conn.close()

if not df.empty:
    df_pivot = (
        df.pivot_table(
            index="timestamp", columns="type", values="value", aggfunc="sum"
        )
        .fillna(0)
    )
    for col in ["Actual", "Forecast"]:
        if col not in df_pivot.columns:
            df_pivot[col] = 0
    df_html = df_pivot.tail(12).iloc[::-1]

    df_actual = df[df["type"] == "Actual"]
    latest_ts = df_actual["timestamp"].max()
    df_latest = df_actual[df_actual["timestamp"] == latest_ts]

    total_load = df_latest["value"].sum()
    df_latest = df_latest.copy()
    df_latest["percentage"] = (df_latest["value"] / total_load) * 100

    major_countries = df_latest[df_latest["percentage"] >= 10.0]
    balkan_countries = df_latest[df_latest["percentage"] < 10.0]

    chart_labels = major_countries["country"].tolist()
    chart_values = major_countries["value"].tolist()

    if not balkan_countries.empty:
        chart_labels.append("Балкани")
        chart_values.append(balkan_countries["value"].sum())

    html = f"""<!DOCTYPE html><html><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>ЄС Енергомоніторинг</title>
    <script src="https://jsdelivr.net"></script>
    <style>
        body{{font-family:Arial,sans-serif;margin:20px;background:#f4f6f9;color:#333;}}
        h2{{text-align:center;color:#2c3e50;margin-top:30px;}}
        .container{{max-width:800px;margin:0 auto;background:white;padding:20px;box-shadow:0 4px 6px rgba(0,0,0,0.1);border-radius:8px;}}
        table{{width:100%;border-collapse:collapse;margin-top:20px;}}
        th,td{{padding:12px;text-align:center;border-bottom:1px solid #ddd;}}
        th{{background:#34495e;color:white;}}
        .act{{color:#2ecc71;font-weight:bold;}}
        .forc{{color:#3498db;font-weight:bold;}}
        .info{{text-align:center;color:#7f8c8d;margin-bottom:20px;}}
        .chart-box{{max-width:450px;margin: 20px auto;}}
    </style></head>
    <body>
        <div class="container">
            <h2>📊 Розподіл поточного навантаження ЕС</h2>
            <div class="info">Часовий зріз діаграми: {latest_ts} CET (Сума: {int(total_load):,} МВт)</div>
            <div class="chart-box"><canvas id="pieChart"></canvas></div>
            
            <h2>📊 Загальне споживання ЕС (Останні 12 інтервалів)</h2>
            <table><tr><th>Час (CET)</th><th>Сума Факту ЕС (МВт)</th><th>Сума Прогнозу ЕС (МВт)</th></tr>"""

    for idx, row in df_html.iterrows():
        html += f"<tr><td>{idx}</td><td class='act'>{int(row['Actual']):,}</td><td class='forc'>{int(row['Forecast']):,}</td></tr>"

    html += f"""</table>
        </div>
        <script>
            const ctx = document.getElementById('pieChart').getContext('2d');
            new Chart(ctx, {{
                type: 'pie',
                data: {{
                    labels: {str(chart_labels)},
                    datasets: [{{
                        data: {str(chart_values)},
                        backgroundColor: ['#2ecc71', '#3498db', '#9b59b6', '#e67e22', '#e74c3c', '#1abc9c', '#f1c40f', '#34495e', '#a0a0a0']
                    }}]
                }},
                options: {{
                    responsive: true,
                    plugins: {{ legend: {{ position: 'right' }} }}
                }}
            }});
        </script>
    </body></html>"""

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)
    print("\n✅ Готово! Файли записані у /storage/emulated/0/1")
else:
    print("\n❌ Дані не знайдено.")
