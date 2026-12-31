"""Key-free weather facts from Open-Meteo and the US National Weather Service."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from http.client import HTTPException
import json
import math
import re
from urllib.parse import urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from response_cache import TTLCache

_PRIMARY_CITIES = {
    "la": "Los Angeles, CA",
    "nyc": "New York, NY",
    "sf": "San Francisco, CA",
    "chicago": "Chicago, IL",
}
_GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
_FORECAST = "https://api.open-meteo.com/v1/forecast"
_AIR_QUALITY = "https://air-quality-api.open-meteo.com/v1/air-quality"
_NWS = "https://api.weather.gov"
_PROVIDER_HOSTS = frozenset({"geocoding-api.open-meteo.com", "api.open-meteo.com",
                             "air-quality-api.open-meteo.com", "api.weather.gov", "api.zippopotam.us"})
_TIMEOUT = 5
_MAX_RESPONSE = 1_000_000
_LOCATIONS = TTLCache(max_entries=128, default_ttl_sec=3600)
_ZIP = re.compile(r"(?<!\w)([0-9]{5})(?:-[0-9]{4})?(?!\w)")
_REQUEST_TIME = r"(?:today|tomorrow|tmrw|tmr|tonight|this (?:weekend|wknd|week)|(?:right|rite) now)"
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
_STATE_CODES = {name.casefold(): code for code, name in _STATES.items()}
_STATE_PREFIX = re.compile(
    r"^(" + "|".join(sorted((*_STATES.values(), *_STATES), key=len, reverse=True))
    + r")[, ]+([\w][\w .’'-]*)$", re.I
)
_CAPITALS = dict(zip(_STATES, (
    "Montgomery|Juneau|Phoenix|Little Rock|Sacramento|Denver|Hartford|Dover|Washington|Tallahassee|Atlanta|"
    "Honolulu|Boise|Springfield|Indianapolis|Des Moines|Topeka|Frankfort|Baton Rouge|Augusta|Annapolis|"
    "Boston|Lansing|Saint Paul|Jackson|Jefferson City|Helena|Lincoln|Carson City|Concord|Trenton|"
    "Santa Fe|Albany|Raleigh|Bismarck|Columbus|Oklahoma City|Salem|Harrisburg|Providence|"
    "Columbia|Pierre|Nashville|Austin|Salt Lake City|Montpelier|Richmond|Olympia|Charleston|"
    "Madison|Cheyenne"
).split("|"), strict=True))
_STATE_METROS = {
    "CA": ("Los Angeles", "San Diego", "San Francisco"),
    "FL": ("Miami", "Orlando", "Tampa"),
    "KY": ("Louisville", "Lexington", "Bowling Green"),
    "NY": ("New York", "Buffalo", "Rochester"),
    "OH": ("Cleveland", "Cincinnati", "Toledo"),
}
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


class _WeatherRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, url):
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc != urlsplit(request.full_url).netloc:
            raise URLError("A weather provider redirected to another origin.")
        return super().redirect_request(request, fp, code, message, headers, url)


urlopen = build_opener(_WeatherRedirect()).open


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
    rain_percent: float | None = None
    uv_index: float | None = None


@dataclass(frozen=True)
class ForecastHour:
    time: str
    temperature_f: float | None
    condition: str
    rain_percent: float | None


@dataclass(frozen=True)
class Forecast:
    location: Location
    current: Conditions
    days: tuple[ForecastDay, ...]
    source: str
    source_url: str
    current_is_forecast: bool = False
    hours: tuple[ForecastHour, ...] = ()
    air_quality: float | None = None
    air_url: str = ""
    alerts: tuple[str, ...] | None = None
    alerts_url: str = ""
    time_zone: str = ""


@dataclass(frozen=True)
class RegionalForecast:
    name: str
    forecasts: tuple[Forecast, ...]
    missing: tuple[str, ...]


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
    target = urlsplit(url)
    if target.scheme != "https" or target.netloc not in _PROVIDER_HOSTS:
        raise ValueError("Unrecognized weather provider")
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
    if _ZIP.fullmatch(text) or _STATE_SUFFIX.fullmatch(text) or _state_code(text):
        return text
    if match := re.fullmatch(r"(?:in|for|at) (.+)", text, re.I):
        return match[1]
    return ""


def _state_code(location):
    if location.casefold() in _PRIMARY_CITIES:
        return None
    return location.upper() if location.upper() in _STATES else _STATE_CODES.get(location.casefold())


def request_location(text, model_location=""):
    """Take a location from a request the router already identified as weather."""
    match = _REQUEST_LOCATION.search(text)
    if not match:
        if zip_match := _ZIP.search(text):
            return zip_match[0]
        if model_location:
            literal = re.sub(r"[, ]+", " ", model_location).strip()
            match = re.search(r"(?<!\w)" + re.escape(literal) + r"(?!\w)",
                              re.sub(r"[, ]+", " ", text), re.I)
            if match:
                return match[0]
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
        elif match := re.fullmatch(r"(.+?)[, ]+([a-zA-Z]{2})", query):
            query = match[1]
            country = match[2].upper()
            params["countryCode"] = "GB" if country == "UK" else country
    names = (query,)
    if params.get("countryCode") == "US" and query.casefold().startswith("st "):
        names = (query, "St." + query[2:])
    for name in names:
        params["name"] = name
        results = _json(f"{_GEOCODE}?{urlencode(params)}", cancelled).get("results", [])
        for place in results:
            country = place.get("country_code", "")
            if params.get("countryCode") and country != params["countryCode"]:
                continue
            if state and place.get("admin1", "").casefold() != state:
                continue
            if name.isdecimal() and name not in place.get("postcodes", []):
                continue
            if not name.isdecimal() and place["name"].casefold() != name.casefold():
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
        daily="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,uv_index_max",
        hourly="temperature_2m,weather_code,precipitation_probability",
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
                             _optional_number(low), _condition(code),
                             rain_percent=_optional_number(rain), uv_index=_optional_number(uv))
                 for day, high, low, code, rain, uv in zip(
                     daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"],
                     daily["weather_code"], daily.get("precipitation_probability_max", [None]*len(daily["time"])),
                     daily.get("uv_index_max", [None]*len(daily["time"])), strict=True))
    if not days or not any(day.high_f is not None or day.low_f is not None for day in days):
        raise ValueError("Missing daily weather forecast")
    hourly = payload.get("hourly") or {}
    since = datetime.fromisoformat(stamp).replace(minute=0, second=0, microsecond=0).isoformat(timespec="minutes")
    hours = tuple(ForecastHour(hour, _optional_number(temp), _condition(code), _optional_number(rain))
                  for hour, temp, code, rain in zip(hourly.get("time", ()), hourly.get("temperature_2m", ()),
                                                    hourly.get("weather_code", ()),
                                                    hourly.get("precipitation_probability", ()))
                  if hour >= since)
    return Forecast(place, conditions, days, "Open-Meteo", url, hours=hours, time_zone=payload.get("timezone") or "")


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


def _nws_hourly_condition(hour):
    # A range cannot be represented as one speed. Report the high end.
    speeds = re.findall(r"\d+(?:\.\d+)?", hour.get("windSpeed") or "")
    return Conditions(hour["startTime"], _nws_temp(hour), None,
                      hour.get("shortForecast") or "Unavailable", _nws_value(hour, "relativeHumidity"),
                      max(map(float, speeds), default=None), hour.get("windDirection") or "")


def _nws_forecast(place, cancelled, *, hourly=False):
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
        rain = max((value for p in (daytime, night) if p
                    and (value := _nws_value(p, "probabilityOfPrecipitation")) is not None), default=None)
        days.append(ForecastDay(day, _nws_temp(daytime) if daytime else None,
                                _nws_temp(night) if night else None,
                                (daytime or night).get("shortForecast") or "Unavailable",
                                (night.get("shortForecast") or "") if daytime and night else "", rain))
    if not days:
        raise ValueError("Missing NWS forecast periods")
    is_forecast = False
    hours = ()
    if hourly:
        try:
            hours = _nws_json(point["forecastHourly"], cancelled)["properties"]["periods"]
        except _DATA_ERRORS:
            pass
    try:
        conditions = _nws_observation(point["observationStations"], cancelled)
    except _DATA_ERRORS:
        hours = hours or _nws_json(point["forecastHourly"], cancelled)["properties"]["periods"]
        conditions = _nws_hourly_condition(hours[0])
        is_forecast = True
    outlook = tuple(ForecastHour(p["startTime"], _nws_temp(p), p.get("shortForecast") or "Unavailable",
                                 _nws_value(p, "probabilityOfPrecipitation")) for p in hours[:8])
    return Forecast(place, conditions, tuple(days), "National Weather Service", forecast_url, is_forecast, outlook,
                    time_zone=point.get("timeZone") or "")


def forecast_details(request):
    """Choose supplemental data for a request already routed to weather."""
    return frozenset(key for key, pattern in (
        ("hourly", r"\b(?:hourly|by the hour|next \d+ hours?)\b"),
        ("air", r"\b(?:air quality|aqi|particulates?)\b"),
        ("alerts", r"\b(?:alerts?|severe|warnings?|weather advisories)\b"),
    ) if re.search(pattern, request, re.I))


def _extra_weather(forecast, details, cancelled):
    place = forecast.location
    if "air" in details:
        url = _AIR_QUALITY + "?" + urlencode(dict(latitude=place.latitude, longitude=place.longitude,
                                                  timezone="auto", current="us_aqi"))
        try:
            aqi = _number(_json(url, cancelled)["current"]["us_aqi"])
            forecast = replace(forecast, air_quality=aqi, air_url=url)
        except _DATA_ERRORS:
            pass
    if "alerts" in details and place.country_code == "US":
        url = f"{_NWS}/alerts/active?point={place.latitude:.4f},{place.longitude:.4f}"
        try:
            features = _nws_json(url, cancelled)["features"]
            alerts = tuple(" ".join(item["properties"]["headline"].split())[:220] for item in features[:5])
            forecast = replace(forecast, alerts=alerts, alerts_url=url)
        except _DATA_ERRORS:
            pass
    return forecast


def _public_place(location, cancelled):
    query = " ".join(location.split())
    key = query.casefold()
    if place := _LOCATIONS.get("weather", key):
        if cancelled():
            from model import Stopped
            raise Stopped()
        return place
    def resolve():
        prefix = _STATE_PREFIX.fullmatch(query)
        if prefix and not (_STATE_SUFFIX.fullmatch(query) or _ZIP.search(query)):
            state, city = prefix.groups()
            try:
                return _geocode(f"{city}, {state}", cancelled)
            except _LocationNotFound:
                # A state name can also be the start of an ordinary city name.
                pass
        return _geocode(query, cancelled)

    try:
        place = resolve()
    except (OSError, HTTPException) as error:
        if isinstance(error, HTTPError) and error.code < 500:
            raise
        place = resolve()
    _LOCATIONS.set("weather", key, place)
    return place


def _city_forecast(location, details, cancelled):
    try:
        place = _public_place(location, cancelled)
    except _LocationNotFound:
        raise
    except _DATA_ERRORS as error:
        raise WeatherError("The location service is unavailable right now. Please try again shortly.") from error
    try:
        forecast = _open_meteo(place, cancelled)
    except _DATA_ERRORS:
        if place.country_code == "US":
            try:
                forecast = _nws_forecast(place, cancelled, hourly="hourly" in details)
            except _DATA_ERRORS:
                forecast = None
        else:
            forecast = None
    if forecast is None:
        raise WeatherError(f"Weather data for {place.name} is unavailable right now. Please try again shortly.")
    return _extra_weather(forecast, details, cancelled)


def lookup(location, *, cancelled=lambda: False, details=frozenset()):
    """Resolve a public location to provider-attributed weather facts."""
    code = _state_code(location.strip())
    if not code:
        return _city_forecast(location, details, cancelled)
    cities = (_CAPITALS[code], *_STATE_METROS.get(code, ()))

    def get_city(city):
        try:
            return city, _city_forecast(f"{city}, {code}", details, cancelled)
        except WeatherError:
            return city, None

    with ThreadPoolExecutor(max_workers=len(cities)) as pool:
        items = tuple(pool.map(get_city, cities))
    forecasts = tuple(forecast for _, forecast in items if forecast)
    missing = tuple(city for city, forecast in items if forecast is None)
    if not forecasts:
        raise WeatherError(f"Weather data for {_STATES[code]} is unavailable right now. Please try again shortly.")
    return RegionalForecast(_STATES[code], forecasts, missing)


def _temperature(fahrenheit, unit=""):
    if fahrenheit is None:
        return "unavailable"
    degrees_f = f"{round(fahrenheit)}°F"
    degrees_c = f"{round((fahrenheit - 32) * 5 / 9)}°C"
    return {"celsius": degrees_c, "fahrenheit": degrees_f}.get(unit, f"{degrees_f} ({degrees_c})")


def format_forecast(forecast, request):
    """Render a direct answer in both unit systems, with a local-date outlook."""
    if isinstance(forecast, RegionalForecast):
        lead = f"**{forecast.name} regional weather**\n\nConditions vary by city."
        if forecast.missing:
            lead += " Data unavailable for " + ", ".join(forecast.missing) + "."
        return "\n\n".join((lead, *(format_forecast(city, request) for city in forecast.forecasts)))
    unit = re.search(r"\b(?:in|use) (?:degrees )?(celsius|fahrenheit)\b", request, re.I)
    unit = unit[1].casefold() if unit else ""
    current = forecast.current
    heading = "Latest hourly forecast" if forecast.current_is_forecast else "Current conditions"
    stamp = current.time.replace("T", " ")
    wind = ("unavailable" if current.wind_mph is None else
            f"{current.wind_mph:.0f} mph ({current.wind_mph * 1.609344:.0f} km/h)")
    if current.wind_direction and current.wind_mph is not None:
        wind = f"{current.wind_direction} {wind}"
    humidity = "unavailable" if current.humidity_percent is None else f"{current.humidity_percent:.0f}%"
    lines = [f"**Weather for {forecast.location.name}**", "",
             f"{heading} ({stamp}): {current.condition}, {_temperature(current.temperature_f, unit)}.",
             f"Feels like {_temperature(current.feels_like_f, unit)}. Wind {wind}.",
             f"Humidity {humidity}."]
    if re.fullmatch(r"[A-Za-z0-9/_+.-]{1,80}", forecast.time_zone):
        lines.append(f"Times shown in {forecast.time_zone}.")
    today = forecast.days[0].day

    def outlook(title, days):
        lines.extend(("", f"**{title}**"))
        for entry in days:
            night = f". Overnight: {entry.overnight_condition}" if entry.overnight_condition else ""
            rain = f" Precipitation chance {entry.rain_percent:.0f}%." if entry.rain_percent is not None else ""
            uv = f" UV index {entry.uv_index:.1f}." if entry.uv_index is not None else ""
            lines.append(f"- {entry.day:%a, %b %d}: {entry.condition}{night}. "
                         f"High {_temperature(entry.high_f, unit)}, low {_temperature(entry.low_f, unit)}.{rain}{uv}")
        if not days:
            lines.append("Forecast unavailable for these dates.")

    if re.search(r"\b(?:this )?(?:weekend|wknd)\b", request, re.I):
        saturday = today + timedelta(days=(5 - today.weekday()) % 7)
        if today.weekday() == 6:
            saturday = today - timedelta(days=1)
        outlook("Weekend forecast", tuple(day for day in forecast.days
                                          if saturday <= day.day <= saturday + timedelta(days=1)))
    if re.search(r"\b(?:tomorrow|tmrw|tmr)\b", request, re.I):
        outlook("Tomorrow", tuple(day for day in forecast.days if day.day == today + timedelta(days=1)))
    details = forecast_details(request)
    if "hourly" in details:
        lines.extend(("", "**Hourly forecast (local time)**"))
        for hour in forecast.hours[:8]:
            rain = f". Precipitation chance {hour.rain_percent:.0f}%" if hour.rain_percent is not None else ""
            lines.append(f"- {hour.time.replace('T', ' ')[:16]}: {hour.condition}, "
                         f"{_temperature(hour.temperature_f, unit)}{rain}.")
        if not forecast.hours:
            lines.append("Hourly data unavailable.")
    outlook("3-day outlook", forecast.days[:3])
    if "alerts" in details:
        if forecast.alerts is None:
            lines.extend(("", "Official alert data unavailable for this location."))
        else:
            headlines = forecast.alerts or ("No active alerts reported for this point.",)
            lines.extend(("", "**National Weather Service alerts**", *("- " + item for item in headlines),
                          f"[Official alert feed]({forecast.alerts_url})"))
    if "air" in details:
        context = ("Air quality data unavailable." if forecast.air_quality is None else
                   f"US AQI {forecast.air_quality:.0f}. [Open-Meteo air quality]({forecast.air_url})")
        lines.extend(("", context))
    lines.extend(("", f"Source: [{forecast.source}]({forecast.source_url})"))
    lines.extend(("", "For a different location, ask for the weather in another city or ZIP code."))
    return "\n".join(lines)
