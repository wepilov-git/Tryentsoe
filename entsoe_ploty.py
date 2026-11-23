import os
import sqlite3
import webbrowser
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from datetime import datetime

# Шлях до вашої бази даних
DB_PATH = r"/storage/emulated/0/1/entsoe_data.db"

def load_data_from_db(country, hours_back=24):
    """Вивантажує дані з БД за останні X годин для обраної країни"""
if not os.path.exists(DB_PATH):
print(f"Помилка: База даних за шляхом {DB_PATH} не знайдена!")
return None, None

conn = sqlite3.connect(DB_PATH)

# 1. Запит на фактичне/прогнозне споживання та ціни
query_main = f"""
SELECT
lf.timestamp,
lf.actual_load,
lf.forecast_load,
dp.price
FROM load_and_forecast lf
LEFT JOIN day_ahead_prices dp
ON lf.country = dp.country AND lf.timestamp = dp.timestamp
WHERE lf.country = '{country}'
ORDER BY lf.timestamp DESC
LIMIT {hours_back}
"""
df_main = pd.read_sql_query(query_main, conn)

# 2. Запит на фактичну генерацію за джерелами
query_gen = f"""
SELECT timestamp, production_type, generation_value
FROM generation_actual
WHERE country = '{country}'
AND timestamp >= (SELECT MIN(timestamp) FROM ({query_main}))
ORDER BY timestamp ASC, production_type ASC
"""
df_gen = pd.read_sql_query(query_gen, conn)
conn.close()

if df_main.empty:
print(f"Немає даних для країни {country} за останні {hours_back} годин.")
return None, None

# Перевертаємо дані у хронологічний порядок (від минулого до теперішнього)
df_main = df_main.iloc[::-1].reset_index(drop=True)
df_main['timestamp'] = pd.to_datetime(df_main['timestamp'])

if not df_gen.empty:
df_gen['timestamp'] = pd.to_datetime(df_gen['timestamp'])
# Трансформуємо таблицю: типи генерації стають окремими колонками
df_gen_pivot = df_gen.pivot(index='timestamp', columns='production_type', values='generation_value').fillna(0)
else:
df_gen_pivot = pd.DataFrame()

return df_main, df_gen_pivot

def plot_and_open_in_browser(country, hours_back=24):
"""Будує інтерактивний дашборд та автоматично відкриває його в браузері"""
df_main, df_gen = load_data_from_db(country, hours_back)

if df_main is None:
return

# Створюємо графік з двома незалежними осями Y (ліва — МВт, права — EUR)
fig = make_subplots(specs=[[{"secondary_y": True}]])

# 1. Структура генерації (Накладання шарів / Stacked Area)
if not df_gen.empty:
for column in df_gen.columns:
fig.add_trace(
go.Scatter(
x=df_gen.index,
y=df_gen[column],
name=f"Ген: {column}",
mode='lines',
stackgroup='energy_group', # Об'єднує графіки в один накопичувальний шар
line=dict(width=0.5),
),
secondary_y=False
)

# 2. Фактичне споживання електроенергії (Жирна чорна лінія)
fig.add_trace(
go.Scatter(
x=df_main['timestamp'],
y=df_main['actual_load'],
name="Фактичне споживання (Load)",
line=dict(color='black', width=3.5),
mode='lines+markers'
),
secondary_y=False
)

# 3. Прогноз споживання (Пунктирна лінія)
fig.add_trace(
go.Scatter(
x=df_main['timestamp'],
y=df_main['forecast_load'],
name="Прогноз споживання",
line=dict(color='dimgray', width=2, dash='dash'),
mode='lines'
),
secondary_y=False
)

# 4. Ціни Day-Ahead ринку на праву вісь Y (Яскрава червона лінія)
fig.add_trace(
go.Scatter(
x=df_main['timestamp'],
y=df_main['price'],
name="Ціна Day-Ahead (EUR/MWh)",
line=dict(color='crimson', width=2.5),
mode='lines+markers',
connectgaps=True
),
secondary_y=True
)

# Кастомізація зовнішнього вигляду дашборду
fig.update_layout(
title=dict(
text=f"Енергобаланс та ціни ринку [{country}] за останні {hours_back} годин",
x=0.5,
font=dict(size=18, color='black')
),
xaxis_title="Дата та час (Europe/Brussels)",
template="plotly_white",
hovermode="x unified", # Показує підказки для всіх ліній одночасно при наведенні
legend=dict(
orientation="h",
yanchor="top",
y=-0.15,
xanchor="center",
x=0.5
),
margin=dict(l=50, r=50, t=60, b=100)
)

# Налаштування підписів осей
fig.update_yaxes(title_text="<b>Потужність (MW)</b>", secondary_y=False, gridcolor='rgba(200,200,200,0.3)')
fig.update_yaxes(title_text="<b>Ціна (EUR/MWh)</b>", secondary_y=True, showgrid=False)

# Зберігаємо тимчасовий HTML файл у папку з базою даних
output_html = f"/storage/emulated/0/Download/dashboard_{country}.html"
fig.write_html(output_html)
print(f"Графік збережено у файл: {output_html}")

# --- Команда на відображення в браузері ---
print("Відкриваємо графік у браузері...")

# Спроба №1: Стандартний метод Plotly (добре працює на ПК)
fig.show()

# Спроба №2: Примусове відкриття файлу через системний браузер (надійніше для Android/Termux)
try:
webbrowser.open(f"file://{output_html}")
except Exception as e:
print(f"Не вдалося автоматично відкрити вкладку: {e}")
print(f"Ви можете відкрити файл вручну за цим шляхом через провідник.")

if name == "main":
# Вкажіть код країни, яку хочете проаналізувати ('DE', 'FR', 'NL', 'BE' і т.д.)
# Та кількість годин для ретроспективи
plot_and_open_in_browser(country='DE', hours_back=24)


