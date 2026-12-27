"""Key-free weather facts from Open-Meteo and the US National Weather Service."""

from dataclasses import dataclass
from datetime import date, timedelta
from http.client import HTTPException
import json
import math
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

_PRIMARY_CITIES = {
    "la": "Los Angeles, CA",
    "nyc": "New York, NY",
    "sf": "San Francisco, CA",
    "chicago": "Chicago, IL",
}
_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_NWS = "https://api.weather.gov"
_TIMEOUT = 5
_MAX_RESPONSE = 1_000_000
_ZIP = re.compile(r"(?<!\w)([0-9]{5})(?:-[0-9]{4})?(?!\w)")
_REQUEST_TIME = r"(?:today|tomorrow|tmrw|tmr|tonight|this (?:weekend|week)|(?:right|rite) now)"
_REQUEST_LOCATION = re.compile(
    r"\b(?:in|for|at) (?P<place>[\w .,'’-]{1,100}?)"
    rf"(?: {_REQUEST_TIME})?[.?!]*$",
    re.I,
)
_STATES = dict(entry.split(":", 1) for entry in (
    "AL:Alabama|AK:Alaska|AZ:Arizona|AR:Arkansas|CA:California|CO:Colorado|CT:Connecticut|"
    "DE:Delaware|DC:District of Columbia|FL:Florida|GA:Georgia|HI:Hawaii|ID:Idaho|IL:Illinois|"
    "IN:Indiana|IA:Iowa|KS:Kansas|KY:Kentucky|LA:Louisiana|ME:Maine|MD:Maryland|MA:Massachusetts|"
    "MI:Michigan|MN:Minnesota|MS:Mississippi|MO:Missouri|MT:Montana|NE:Nebraska|NV:Nevada|"
    "NH:New Hampshire|NJ:New Jersey|NM:New Mexico|NY:New York|NC:North Carolina|ND:North Dakota|"
    "OH:Ohio|OK:Oklahoma|OR:Oregon|PA:Pennsylvania|RI:Rhode Island|SC:South Carolina|"
    "SD:South Dakota|TN:Tennessee|TX:Texas|UT:Utah|VT:Vermont|VA:Virginia|WA:Washington|"
    "WV:West Virginia|WI:Wisconsin|WY:Wyoming"
).split("|"))
_STATE_SUFFIX = re.compile(
    r"^(.+?)[, ]+(" + "|".join((*_STATES, *_STATES.values())) + r")$", re.I
)
_CONDITIONS = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Freezing fog", 51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle",
    56: "Light freezing drizzle", 57: "Freezing drizzle", 61: "Light rain", 63: "Rain",
    65: "Heavy rain", 66: "Light freezing rain", 67: "Freezing rain", 71: "Light snow",
    73: "Snow", 75: "Heavy snow", 77: "Snow grains", 80: "Light rain showers",
    81: "Rain showers", 82: "Heavy rain showers", 85: "Light snow showers", 86: "Snow showers",
    95: "Thunderstorms", 96: "Thunderstorms with hail", 99: "Thunderstorms with heavy hail",
}
_DATA_ERRORS = (OSError, HTTPException, ValueError, KeyError, TypeError, IndexError, AttributeError)


class WeatherError(ValueError):
    """A lookup could not supply weather facts."""


class _LocationNotFound(WeatherError):
    pass


@dataclass(frozen=True)
class Location:
    name: str
    latitude: float
    longitude: float
    country_code: str


@dataclass(frozen=True)
class Conditions:
    time: str
    temperature_f: float
    feels_like_f: float | None
    condition: str
    humidity_percent: float | None
    wind_mph: float | None
    wind_direction: str


@dataclass(frozen=True)
class ForecastDay:
    day: date
    high_f: float | None
    low_f: float | None
    condition: str
    overnight_condition: str = ""


@dataclass(frozen=True)
class Forecast:
    location: Location
    current: Conditions
    days: tuple[ForecastDay, ...]
    source: str
    source_url: str
    current_is_forecast: bool = False


def _number(value):
    if isinstance(value, bool):
        raise ValueError("Expected a numeric weather field")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError("Expected a finite weather value")
    return result


def _optional_number(value):
    return None if value is None else _number(value)


def _location(name, latitude, longitude, country):
    lat, lon = _number(latitude), _number(longitude)
    if not name or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        raise ValueError("Invalid weather location")
    return Location(name, lat, lon, country)


def _json(url, cancelled):
    if cancelled():
        from model import Stopped
        raise Stopped()
    request = Request(url, headers={
        "User-Agent": "Relay-PC weather (https://github.com/dr3whop/Relay-PC)",
        "Accept": "application/geo+json, application/json",
    })
    with urlopen(request, timeout=_TIMEOUT) as response:
        raw = response.read(_MAX_RESPONSE + 1)
    if len(raw) > _MAX_RESPONSE:
        raise ValueError("Weather response exceeds the size limit")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("error"):
        raise ValueError("Invalid weather response")
    return payload


def location_reply(text):
    """Recognize an explicit location in reply to a weather clarification."""
    if _ZIP.fullmatch(text) or _STATE_SUFFIX.fullmatch(text):
        return text
    if match := re.fullmatch(r"(?:in|for|at) (.+)", text, re.I):
        return match[1]
    return ""


def request_location(text, model_location=""):
    """Take a location from a request the router already identified as weather."""
    match = _REQUEST_LOCATION.search(text)
    if not match:
        return ""
    place = match["place"].strip(" .,")
    if re.fullmatch(_REQUEST_TIME, place, re.I):
        return ""
    suggestion = model_location.split(",", 1)[0].strip()
    # A model spelling can repair two nearby letters swapped in a city name.
    # Do not carry a region or an unrelated inferred location from the model.
    if place.isalpha() and suggestion.isalpha() and len(place) == len(suggestion):
        original, corrected = place.casefold(), suggestion.casefold()
        differences = [i for i, (left, right) in enumerate(zip(original, corrected)) if left != right]
        if len(differences) == 2:
            start, end = differences
            if end - start <= 2 and original[start] == corrected[end] and original[end] == corrected[start]:
                return suggestion
    return place


def _geocode(query, cancelled):
    query = _PRIMARY_CITIES.get(query.casefold(), query)
    if match := _ZIP.search(query):
        zipcode = match[1]
        try:
            place = _json("https://api.zippopotam.us/us/" + zipcode, cancelled)["places"][0]
            return _location(f"{place['place name']}, {place['state abbreviation']} {zipcode}",
                             place["latitude"], place["longitude"], "US")
        except _DATA_ERRORS:
            params = dict(name=zipcode, countryCode="US", count=20, language="en")
            state = None
            query = zipcode
    else:
        params = dict(count=20, language="en")
        state = None
        if match := _STATE_SUFFIX.fullmatch(query):
            query = match[1]
            state = _STATES.get(match[2].upper(), match[2]).casefold()
            params["countryCode"] = "US"
        params["name"] = query
    results = _json(f"{_GEOCODE}?{urlencode(params)}", cancelled).get("results", [])
    for place in results:
        country = place.get("country_code", "")
        if params.get("countryCode") and country != "US":
            continue
        if state and place.get("admin1", "").casefold() != state:
            continue
        if query.isdecimal() and query not in place.get("postcodes", []):
            continue
        if not query.isdecimal() and place["name"].casefold() != query.casefold():
            continue
        name = ", ".join(dict.fromkeys(filter(None, (place["name"], place.get("admin1"),
                                                   place.get("country")))))
        return _location(name, place["latitude"], place["longitude"], country)
    raise _LocationNotFound("I couldn't find that location. Try a city and state or a US ZIP code.")


def _condition(code):
    return _CONDITIONS.get(_optional_number(code), "Unavailable")


def _direction(degrees):
    directions = ("N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
                  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW")
    return directions[int((degrees % 360 + 11.25) // 22.5) % len(directions)]


def _open_meteo(place, cancelled):
    url = _FORECAST + "?" + urlencode(dict(
        latitude=place.latitude, longitude=place.longitude, timezone="auto",
        forecast_days=7, temperature_unit="fahrenheit", wind_speed_unit="mph",
        current="temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,"
                "wind_speed_10m,wind_direction_10m",
        daily="weather_code,temperature_2m_max,temperature_2m_min",
    ))
    payload = _json(url, cancelled)
    current, daily = payload["current"], payload["daily"]
    direction = _optional_number(current.get("wind_direction_10m"))
    stamp = current["time"]
    date.fromisoformat(stamp[:10])
    conditions = Conditions(stamp, _number(current["temperature_2m"]),
                            _optional_number(current.get("apparent_temperature")),
                            _condition(current.get("weather_code")),
                            _optional_number(current.get("relative_humidity_2m")),
                            _optional_number(current.get("wind_speed_10m")),
                            "" if direction is None else _direction(direction))
    days = tuple(ForecastDay(date.fromisoformat(day), _optional_number(high),
                             _optional_number(low), _condition(code))
                 for day, high, low, code in zip(daily["time"], daily["temperature_2m_max"],
                                                 daily["temperature_2m_min"], daily["weather_code"], strict=True))
    if not days or not any(day.high_f is not None or day.low_f is not None for day in days):
        raise ValueError("Missing daily weather forecast")
    return Forecast(place, conditions, days, "Open-Meteo", url)


def _nws_json(url, cancelled):
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc != "api.weather.gov":
        raise ValueError("Unrecognized National Weather Service URL")
    return _json(url, cancelled)


def _nws_value(properties, key):
    return _optional_number((properties.get(key) or {}).get("value"))


def _fahrenheit(celsius):
    return None if celsius is None else celsius * 9 / 5 + 32


def _nws_observation(url, cancelled):
    stations = _nws_json(url, cancelled)["features"]
    station = stations[0]["properties"]["stationIdentifier"]
    if not re.fullmatch(r"[A-Z0-9]+", station):
        raise ValueError("Invalid weather station")
    observation = _nws_json(f"{_NWS}/stations/{station}/observations/latest", cancelled)["properties"]
    # NWS observation temperatures are Celsius and wind is km/h.
    temp = _number(observation["temperature"]["value"])
    feels = _nws_value(observation, "heatIndex")
    if feels is None:
        feels = _nws_value(observation, "windChill")
    wind = _nws_value(observation, "windSpeed")
    direction = _nws_value(observation, "windDirection")
    return Conditions(observation["timestamp"], _fahrenheit(temp),
                      _fahrenheit(temp if feels is None else feels),
                      observation.get("textDescription") or "Unavailable",
                      _nws_value(observation, "relativeHumidity"),
                      None if wind is None else wind / 1.609344,
                      "" if direction is None else _direction(direction))


def _nws_temp(period):
    temperature = _number(period["temperature"])
    return _fahrenheit(temperature) if period.get("temperatureUnit") == "C" else temperature


def _nws_hourly(url, cancelled):
    hour = _nws_json(url, cancelled)["properties"]["periods"][0]
    # A range cannot be represented as one speed. Report the high end.
    speeds = re.findall(r"\d+(?:\.\d+)?", hour.get("windSpeed") or "")
    return Conditions(hour["startTime"], _nws_temp(hour), None,
                      hour.get("shortForecast") or "Unavailable", _nws_value(hour, "relativeHumidity"),
                      max(map(float, speeds), default=None), hour.get("windDirection") or "")


def _nws_forecast(place, cancelled):
    url = f"{_NWS}/points/{place.latitude:.4f},{place.longitude:.4f}"
    point = _nws_json(url, cancelled)["properties"]
    forecast_url = point["forecast"]
    periods = _nws_json(forecast_url, cancelled)["properties"]["periods"]
    grouped = {}
    for period in periods:
        day = date.fromisoformat(period["startTime"][:10])
        grouped.setdefault(day, {})["day" if period["isDaytime"] else "night"] = period
    days = []
    for day, periods in sorted(grouped.items()):
        daytime, night = periods.get("day"), periods.get("night")
        days.append(ForecastDay(day, _nws_temp(daytime) if daytime else None,
                                _nws_temp(night) if night else None,
                                (daytime or night).get("shortForecast") or "Unavailable",
                                (night.get("shortForecast") or "") if daytime and night else ""))
    if not days:
        raise ValueError("Missing NWS forecast periods")
    try:
        conditions = _nws_observation(point["observationStations"], cancelled)
    except _DATA_ERRORS:
        conditions = _nws_hourly(point["forecastHourly"], cancelled)
        return Forecast(place, conditions, tuple(days), "National Weather Service", forecast_url, True)
    return Forecast(place, conditions, tuple(days), "National Weather Service", forecast_url)


def lookup(location, *, cancelled=lambda: False):
    """Resolve a user-provided city or ZIP and return provider-attributed facts."""
    try:
        place = _geocode(location.strip(), cancelled)
    except _LocationNotFound:
        raise
    except _DATA_ERRORS as error:
        raise WeatherError("The location service is unavailable right now. Please try again shortly.") from error
    try:
        return _open_meteo(place, cancelled)
    except _DATA_ERRORS:
        if place.country_code == "US":
            try:
                return _nws_forecast(place, cancelled)
            except _DATA_ERRORS:
                pass
    raise WeatherError(f"Weather data for {place.name} is unavailable right now. Please try again shortly.")


def _temperature(fahrenheit):
    if fahrenheit is None:
        return "unavailable"
    return f"{round(fahrenheit)}°F ({round((fahrenheit - 32) * 5 / 9)}°C)"


def format_forecast(forecast, request):
    """Render a direct answer in both unit systems, with a local-date outlook."""
    current = forecast.current
    heading = "Latest hourly forecast" if forecast.current_is_forecast else "Current conditions"
    stamp = current.time.replace("T", " ")
    wind = ("unavailable" if current.wind_mph is None else
            f"{current.wind_mph:.0f} mph ({current.wind_mph * 1.609344:.0f} km/h)")
    if current.wind_direction and current.wind_mph is not None:
        wind = f"{current.wind_direction} {wind}"
    humidity = "unavailable" if current.humidity_percent is None else f"{current.humidity_percent:.0f}%"
    lines = [f"**Weather for {forecast.location.name}**", "",
             f"{heading} ({stamp}): {current.condition}, {_temperature(current.temperature_f)}.",
             f"Feels like {_temperature(current.feels_like_f)}. Wind {wind}.",
             f"Humidity {humidity}."]
    today = forecast.days[0].day

    def outlook(title, days):
        lines.extend(("", f"**{title}**"))
        for entry in days:
            night = f". Overnight: {entry.overnight_condition}" if entry.overnight_condition else ""
            lines.append(f"- {entry.day:%a, %b %d}: {entry.condition}{night}. "
                         f"High {_temperature(entry.high_f)}, low {_temperature(entry.low_f)}.")
        if not days:
            lines.append("Forecast unavailable for these dates.")

    if re.search(r"\b(?:this )?weekend\b", request, re.I):
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        if today.weekday() == 6:
            saturday = today - timedelta(days=1)
        outlook("Weekend forecast", tuple(day for day in forecast.days
                                          if saturday <= day.day <= saturday + timedelta(days=1)))
    outlook("3-day outlook", forecast.days[:3])
    lines.extend(("", f"Source: [{forecast.source}]({forecast.source_url})"))
    lines.extend(("", "For a different location, ask for the weather in another city or ZIP code."))
    return "\n".join(lines)
