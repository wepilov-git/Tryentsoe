import os
import pandas as pd
from entsoe import EntsoePandasClient
from entsoe.mappings import Area
import plotly.graph_objects as go

# Настройка полного отображения таблиц в консоли
pd.set_option('display.max_columns', None)
pd.set_option('display.max_rows', None)
pd.set_option('display.width', 1000)

# Переходим в рабочую директорию
os.chdir('/storage/emulated/0/1')

# 1. Ваш рабочий API-ключ ENTSO-E
API_KEY = "71dbea05-02be-4d8d-9adf-95d5b7df8a17"

# 2. Инициализируем клиента
client = EntsoePandasClient(api_key=API_KEY)

# 3. Задаем временной интервал (ноябрь 2026)
start = pd.Timestamp("2026-11-01", tz="Europe/Berlin")
end = pd.Timestamp("2026-11-08", tz="Europe/Berlin")

# 4. Распределение TSO / стран по трем климатическим зонам
climatic_zones = {
    "Mediterranean": {
        "Spain": Area.ES,
        "Italy": Area.IT,
        "Greece": Area.GR,
        "Slovenia": Area.SI,
        "Croatia": Area.HR,
        "Albania": Area.AL,
        "Portugal": Area.PT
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
        "Sweden": Area.SE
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
        "Finland": Area.FI
    }
}

# 5. Собираем данные по зонам
zone_sums = {}

for zone_name, tso_zones in climatic_zones.items():
    print(f"\n--- Выгрузка данных для зоны: {zone_name} ---")
    all_data_zone = {}
    
    for tso_name, zone in tso_zones.items():
        print(f"Выгрузка данных для {tso_name}...")
        try:
            # Запрос Actual Total Load
            res = client.query_load(zone, start=start, end=end)
            if res is not None and not res.empty:
                if isinstance(res, pd.Series):
                    res = res.to_frame(name=tso_name)
                else:
                    res.columns = [f"{tso_name}_{col}" for col in res.columns]
                
                # Приведение к единой 15-минутной сетке методом Forward Fill
                res = res.resample('15min').ffill()
                all_data_zone[tso_name] = res
            else:
                print(f"Предупреждение: Пустой ответ для {tso_name}")
        except Exception as e:
            print(f"Ошибка при выгрузке {tso_name}: {e}")
            
    # Если данные по зоне есть, считаем общую сумму по горизонтали (axis=1)
    if all_data_zone:
        df_zone = pd.concat(all_data_zone.values(), axis=1)
        df_zone = df_zone.ffill().bfill()
        zone_sums[zone_name] = df_zone.sum(axis=1)

# 6. Обработка данных и вывод таблицы
if zone_sums:
    df_base = pd.DataFrame(zone_sums)
    df_base = df_base.ffill().bfill()
    
    total_sum = df_base.sum(axis=1)
    
    df_final = pd.DataFrame(index=df_base.index)
    df_final['Total_Sum'] = total_sum
    
    for zone in zone_sums.keys():
        df_final[f'{zone}_MW'] = df_base[zone]
        df_final[f'{zone}_%'] = (df_base[zone] / total_sum) * 100
        
    df_output = df_final.round(0).astype(int)
        
    print("\n" + "="*120)
    print("      ИТОГОВАЯ ТАБЛИЦА ПОТРЕБЛЕНИЯ И ПРОЦЕНТНЫХ ДОЛЕЙ ЭНЕРГИИ ПО КЛИМАТИЧЕСКИМ ЗОНАМ ЕВРОПЫ")
    print("                                (Ограничено первыми 50 строками)")
    print("="*120)
    print(df_output.head(50))
    
    # 7. Построение интерактивного графика Plotly за последние 24 часа
    print("\nГенерация интерактивного графика...")
    
    # Берем последние 24 часа данных (96 интервалов по 15 минут)
    df_24h = df_final.tail(96)
    
    fig = go.Figure()
    
    # Добавляем линии для каждой зоны
    fig.add_trace(go.Scatter(
        x=df_24h.index, 
        y=df_24h['Mediterranean_MW'], 
        mode='lines+markers', 
        name='Mediterranean',
        line=dict(color='#17becf', width=2)
    ))
    
    fig.add_trace(go.Scatter(
        x=df_24h.index, 
        y=df_24h['Atlantic_MW'], 
        mode='lines+markers', 
        name='Atlantic',
        line=dict(color='#2ca02c', width=2)
    ))
    
    fig.add_trace(go.Scatter(
        x=df_24h.index, 
        y=df_24h['Eastern_MW'], 
        mode='lines+markers', 
        name='Eastern',
        line=dict(color='#e377c2', width=2)
    ))
    
    # Настройка внешнего вида графика
    fig.update_layout(
        title='Энергопотребление по климатическим зонам за последние 24 часа (15-мин интервалы)',
        xaxis_title='Время (CET)',
        yaxis_title='Мощность (MW)',
        legend_title='Климатические зоны',
        template='plotly_dark',
        xaxis=dict(
            tickformat='%H:%M\n%d.%m',
            dtick=3*3600*1000  # Метки времени каждые 3 часа
        ),
        margin=dict(l=50, r=50, t=80, b=50),
        height=600
    )
    
    # Сохраняем в интерактивный HTML-файл
    output_html = "3zone_chart.html"
    fig.write_html(output_html)
    print(f"✔ График успешно сохранен! Откройте этот файл в браузере: {os.path.abspath(output_html)}")

else:
    print("\nНе удалось получить данные для расчета и построения графика.")
