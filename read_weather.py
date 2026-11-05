import json # module use for reading json files
from pathlib import Path # to help python identify path


# 1. Find the sample/ahore_weather_sample_json  path to this script.

raw_folder = Path(__file__).parent / "data" / "raw"

# Exclude the manually copied sample.
downloads = sorted(
    path
    for path in raw_folder.glob("lahore_weather_*.json")
    if path.name != "lahore_weather_sample.json"
)

if not downloads:
    raise SystemExit("No downloaded files found. Run fetch_weather.py first.")

sample_path = downloads[-1]
print(f"Reading: {sample_path.name}")

# 2.  Read the saved JSON without changing it.

with sample_path.open(encoding="utf-8") as file:
    data = json.load(file)


# save the actual weather data 
weather = data["current"]

# save the weather data units
units = data["current_units"]



# Check that each required measurement is a number.
required_fields = [
    "temperature_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
]

for field in required_fields:
    value = weather.get(field)

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SystemExit(f"Validation failed: {field} must be a number.")

    # Check basic physical limits.
    if not 0 <= weather["relative_humidity_2m"] <= 100:
        raise SystemExit("Validation failed: humidity must be between 0 and 100.")

    if weather["wind_speed_10m"] < 0:
        raise SystemExit("Validation failed: wind speed cannot be negative.")

print("Validation passed.")



print("Lahore — latest saved weather")
print(f"Time: {weather['time']} ({data['timezone']})")
print(f"Temperature: {weather['temperature_2m']} {units['temperature_2m']}")
print(f"Humidity: {weather['relative_humidity_2m']} {units['relative_humidity_2m']}")
print(f"Wind: {weather['wind_speed_10m']} {units['wind_speed_10m']}")