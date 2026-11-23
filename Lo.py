import pandas as pd
from entsoe import EntsoePandasClient
from entsoe.mappings import Area

# 1. Ваш рабочий API-ключ ENTSO-E
API_KEY = "71dbea05-02be-4d8d-9adf-95d5b7df8a17"

# 2. Инициализируем клиента
client = EntsoePandasClient(api_key=API_KEY)

# 3. Задаем актуальный временной интервал (ноябрь 2026)
start = pd.Timestamp("2026-11-01", tz="Europe/Berlin")
end = pd.Timestamp("2026-11-08", tz="Europe/Berlin")

# 4. Зоны TSO Германии
tso_zones = {
    "Amprion": Area.DE_AMPRION,
    "TenneT": Area.DE_TENNET,
    "50Hertz": Area.DE_50HZ,
    "TransnetBW": Area.DE_TRANSNET
}

# 5. Собираем данные
all_data = {}

for tso_name, zone in tso_zones.items():
    print(f"Выгрузка данных для {tso_name}...")
    try:
        # Запрос Actual Total Load
        res = client.query_load(zone, start=start, end=end)
        
        # Защита от пустых ответов
        if res is not None and not res.empty:
            if isinstance(res, pd.Series):
                res = res.to_frame(name=tso_name)
            else:
                res.columns = [f"{tso_name}_{col}" for col in res.columns]
            
            all_data[tso_name] = res
        else:
            print(f"Предупреждение: Сервер вернул пустые данные для {tso_name}")
            
    except Exception as e:
        print(f"Ошибка при выгрузке {tso_name}: {e}")

# 6. Объединяем и сохраняем результаты
if all_data:
    # Объединяем временные ряды разной периодичности (15 мин / 60 мин)
    df = pd.concat(all_data.values(), axis=1)
    
    # Убираем таймзону перед сохранением в Excel
    df.index = df.index.tz_localize(None)
    
    output_file = "germany_load_by_tso.xlsx"
    df.to_excel(output_file)
    print(f"\nДанные успешно выгружены в '{output_file}'!")
    print(df.head())
else:
    print("Не удалось получить валидные данные ни от одного TSO. Проверьте статус ключа.")
