import urllib.request

test_url = "https://meteostat.net"

try:
  req = urllib.request.Request(test_url, headers={"User-Agent": "Mozilla/5.0"})
  with urllib.request.urlopen(req, timeout=10) as response:
    print(f"З'єднання успішне! Код відповіді сервера: {response.status}")
except Exception as e:
  print(f"Помилка доступу до мережі: {e}")