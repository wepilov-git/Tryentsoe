from datetime import datetime
from meteostat import hourly

sample_stations = {
    "06451": "Bruxelles (BE)",
    "10384": "Berlin (DE)",
    "08221": "Madrid (ES)",
    "07156": "Paris (FR)",
    "11518": "Praha (CZ)",
}

start = datetime(2023, 6, 1, 0, 0)
end = datetime(2023, 6, 1, 5, 0)

for code, name in sample_stations.items():
  df = hourly(code, start, end).fetch()
  status = f"OK ({len(df)} рядків)" if not df.empty else "Немає даних"
  print(f"{name} [{code}]: {status}")