import lightgbm as lgb
import numpy as np
import pandas as pd
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_error

# 1. СТВОРЕННЯ СКЛАДНОГО ДАТАСЕТУ (з категоріями)
np.random.seed(42)
n_rows = 50000 # Візьмемо вже великий датасет

data = pd.DataFrame({
    'hour': np.random.randint(0, 24, n_rows),          # Категоріальна ознака
    'day_of_week': np.random.randint(1, 8, n_rows),   # Категоріальна ознака
    'wind_forecast_mwh': np.random.uniform(0, 10000, n_rows),
    'gas_price_ttf': np.random.uniform(25, 60, n_rows), # Ціна газу дуже впливає на електрику
    'dam_price_eur': np.random.uniform(10, 150, n_rows) # Цільова змінна
})

# Визначаємо, які колонки є категоріями
categorical_features = ['hour', 'day_of_week']
for col in categorical_features:
    data[col] = data[col].astype('category') # Обов'язково для LightGBM

# 2. ПІДГՈТОВКА ДАНИХ
X = data.drop('dam_price_eur', axis=1)
y = data['dam_price_eur']

X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

# 3. НАЛАШТУВАННЯ ГІПЕРПАРАМЕТРІВ LIGHTGBM
# Вони набагато гнучкіші, ніж у Scikit-learn
params = {
    'objective': 'regression',      # Задача регресії
    'metric': 'mae',                # Оптимізуємо середню абсолютну помилку
    'boosting_type': 'gbdt',        # Класичний градієнтний бустинг
    'n_estimators': 500,            # Кількість дерев
    'learning_rate': 0.05,          # Швидкість навчання (крок бустингу)
    'num_leaves': 31,               # Максимум листків у дереві (контроль перенавчання)
    'random_state': 42,
    'n_jobs': -1                    # Використовувати всі ядра процесора
}

# 4. СТВОРЕННЯ ТА НАВЧАННЯ МОДЕЛІ
# Використовуємо Scikit-learn-подібний API від LightGBM
model = lgb.LGBMRegressor(**params)

model.fit(
    X_train, y_train,
    eval_set=[(X_test, y_test)],     # Валідація в процесі навчання
    callbacks=[lgb.early_stopping(stopping_rounds=20, verbose=False)] # Зупинити навчання, якщо помилка перестала падати
)

# 5. ОЦІНКА
y_pred = model.predict(X_test)
print(f"MAE на LightGBM: {mean_absolute_error(y_test, y_pred):.2f} EUR/MWh")

# 6. ВАЖЛИВІСТЬ ОЗНАК (Feature Importance)
# Трейдери використовують це, щоб зрозуміти, що зараз рухає ринком
importances = pd.Series(model.feature_importances_, index=X.columns).sort_values(ascending=False)
print("\n📊 Що найбільше впливає на прогноз ціни за версією LightGBM:")
print(importances)
