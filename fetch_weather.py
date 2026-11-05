from datetime import datetime, timezone
from pathlib import Path
from urllib.request import urlopen


url = (
    "https://api.open-meteo.com/v1/forecast"
    "?latitude=31.52&longitude=74.36"
    "&current=temperature_2m,relative_humidity_2m,wind_speed_10m"
)

# Request data, allowing up to 30 seconds for network operations.

with urlopen(url, timeout=30) as response:
    raw_data = response.read()


raw_folder = Path(__file__).parent / "data" / "raw"

# Use a timestamp so each collection has its own file.
timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
output_path = raw_folder / f"lahore_weather_{timestamp}.json"

# Save the original response bytes without changing them.
with output_path.open("xb") as file:
    file.write(raw_data)

print(f"Saved weather response to: {output_path}")
print(f"Downloaded: {len(raw_data)} bytes")