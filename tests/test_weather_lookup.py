from datetime import date, timedelta
from io import BytesIO
import json
from unittest import TestCase, mock
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

import weather_lookup
from model import Stopped


ZIP = {"places": [{"place name": "Hamilton", "state abbreviation": "OH",
                   "latitude": "39.4361", "longitude": "-84.6185"}]}
MONDAY = date(2026, 12, 21)
DATES = [(MONDAY + timedelta(days=day)).isoformat() for day in range(7)]
OPEN_METEO = {
    "current": {"time": "2026-12-21T08:00", "temperature_2m": 32,
                "apparent_temperature": 23, "relative_humidity_2m": 80,
                "weather_code": 71, "wind_speed_10m": 10, "wind_direction_10m": 270},
    "daily": {"time": DATES, "temperature_2m_max": [41] * 7,
              "temperature_2m_min": [23] * 7, "weather_code": [71, 2, 1, 0, 0, 61, 63]},
}
GEOCODES = {"results": [
    {"name": "Oxford", "admin1": "England", "country_code": "GB", "country": "United Kingdom",
     "latitude": 51.75, "longitude": -1.26},
    {"name": "Columbus", "admin1": "Georgia", "country_code": "US", "country": "United States",
     "latitude": 32.46, "longitude": -84.99},
    {"name": "Columbus", "admin1": "Ohio", "country_code": "US", "country": "United States",
     "latitude": 39.96, "longitude": -83.00},
    {"name": "Oxford", "admin1": "Ohio", "country_code": "US", "country": "United States",
     "latitude": 39.51, "longitude": -84.74},
]}
NWS = "https://api.weather.gov"
POINT = {"properties": {"forecast": NWS + "/gridpoints/ILN/1,2/forecast",
                        "forecastHourly": NWS + "/gridpoints/ILN/1,2/forecast/hourly",
                        "observationStations": NWS + "/gridpoints/ILN/1,2/stations"}}
PERIODS = {"properties": {"periods": [
    {"startTime": day + ("T06:00:00-05:00" if daytime else "T18:00:00-05:00"), "isDaytime": daytime,
     "temperature": 40 if daytime else 27, "temperatureUnit": "F",
     "shortForecast": "Sunny" if daytime else "Mostly Clear"}
    for day in DATES for daytime in (True, False)
]}}
STATIONS = {"features": [{"properties": {"stationIdentifier": "KHAO"}}]}
OBSERVATION = {"properties": {
    "timestamp": "2026-12-21T12:00:00+00:00", "temperature": {"value": 0},
    "windChill": {"value": -5}, "heatIndex": {"value": None}, "windDirection": {"value": 90},
    "relativeHumidity": {"value": 72}, "windSpeed": {"value": 16.09344}, "textDescription": "Light Snow",
}}
HOURLY = {"properties": {"periods": [
    {"startTime": "2026-12-21T08:00:00-05:00", "temperature": 34, "temperatureUnit": "F",
     "shortForecast": "Cloudy", "relativeHumidity": {"value": 73}, "windSpeed": "5 to 10 mph",
     "windDirection": "W"},
]}}


class WeatherLookupTests(TestCase):
    def test_state_codes_and_names_use_named_cities_without_losing_partial_forecasts(self):
        expected = {
            "fl": ("Florida", ("Tallahassee", "Miami", "Orlando", "Tampa")),
            "Florida": ("Florida", ("Tallahassee", "Miami", "Orlando", "Tampa")),
            "oh": ("Ohio", ("Columbus", "Cleveland", "Cincinnati", "Toledo")),
            "ky": ("Kentucky", ("Frankfort", "Louisville", "Lexington", "Bowling Green")),
            "ca": ("California", ("Sacramento", "Los Angeles", "San Diego", "San Francisco")),
            "ny": ("New York", ("Albany", "New York", "Buffalo", "Rochester")),
        }
        real_forecast = weather_lookup.Forecast(
            weather_lookup.Location("City", 1, 2, "US"),
            weather_lookup.Conditions("2026-12-21T08:00", 32, 30, "Clear", 60, 3, "N"),
            (weather_lookup.ForecastDay(MONDAY, 41, 23, "Clear"),),
            "Open-Meteo", "https://api.open-meteo.com/v1/forecast")
        for code, (state, cities) in expected.items():
            def city_forecast(query, details, cancelled):
                city = query.split(", ")[0]
                if city == "Tampa":
                    raise weather_lookup.WeatherError("Temporary provider failure")
                return weather_lookup.replace(real_forecast, location=weather_lookup.replace(real_forecast.location, name=city))
            with self.subTest(code=code), mock.patch("weather_lookup._city_forecast", side_effect=city_forecast) as lookup:
                result = weather_lookup.lookup(code)
                self.assertEqual(result.name, state)
                self.assertCountEqual([c.args[0].split(", ")[0] for c in lookup.call_args_list], cities)
                self.assertEqual(result.missing, ("Tampa",) if "Tampa" in cities else ())
                answer = weather_lookup.format_forecast(result, "")
                self.assertIn(cities[0], answer)
                self.assertIn("3-day outlook", answer)

    def test_international_qualified_city_layout_and_provider_details(self):
        london = dict(name="London", admin1="England", country_code="GB", country="United Kingdom",
                      latitude=51.5, longitude=-.12)
        london_ca = dict(london, country_code="CA", country="Canada")
        payload = dict(OPEN_METEO, hourly={"time": ["2026-12-21T07:00", "2026-12-21T08:00"],
                                         "temperature_2m": [31, 32], "weather_code": [2, 71],
                                         "precipitation_probability": [10, 80]})
        payload["daily"] = dict(payload["daily"], precipitation_probability_max=[80]*7, uv_index_max=[2]*7)
        self.respond({"results": [london_ca, london]}, payload, {"current": {"us_aqi": 28}})
        prompt = "Hourly forecast, tomorrow and air quality"
        answer = weather_lookup.format_forecast(
            weather_lookup.lookup("London UK", details=weather_lookup.forecast_details(prompt)), prompt)
        self.assertEqual(parse_qs(urlsplit(self.urls()[0]).query)["countryCode"], ["GB"])
        self.assertIn("London, England, United Kingdom", answer)
        for value in ("08:00", "Tomorrow", "Precipitation chance 80%", "UV index 2.0", "US AQI 28", "Open-Meteo air quality"):
            self.assertIn(value, answer)
        self.assertNotIn("07:00", answer)

    def test_missing_alert_feed_is_distinct_from_no_active_alerts(self):
        prompt = "Severe weather alerts"
        for reply, label in (({"features": []}, "No active alerts reported"),
                             (URLError("offline"), "Official alert data unavailable"),
                             ({"features": [{"properties": {"headline": "Flood Watch"}}]}, "Flood Watch")):
            with self.subTest(reply=reply):
                self.respond(ZIP, OPEN_METEO, reply)
                rendered = weather_lookup.format_forecast(
                    weather_lookup.lookup("45013", details=weather_lookup.forecast_details(prompt)), prompt)
                self.assertIn(label, rendered)
                self.assertIn("3-day outlook", rendered)
    def test_temperature_near_freezing_does_not_display_negative_zero(self):
        from weather_lookup import _temperature

        self.assertEqual(_temperature(31.9), "32°F (0°C)")
        self.assertEqual(_temperature(31), "31°F (-1°C)")

    def setUp(self):
        weather_lookup._LOCATIONS.clear()
        self.addCleanup(weather_lookup._LOCATIONS.clear)
        patcher = mock.patch("weather_lookup.urlopen")
        self.open = patcher.start()
        self.addCleanup(patcher.stop)

    def respond(self, *responses):
        weather_lookup._LOCATIONS.clear()
        def fetch(request, *, timeout):
            self.assertGreater(timeout, 0)
            self.assertLessEqual(timeout, 10)
            self.assertIn("Relay-PC", request.get_header("User-agent"))
            result = next(sequence)
            if isinstance(result, Exception):
                raise result
            return BytesIO(result if isinstance(result, bytes) else json.dumps(result).encode())
        sequence = iter(responses)
        self.open.side_effect = fetch

    def urls(self):
        return [call.args[0].full_url for call in self.open.call_args_list]

    def test_state_first_city_checks_state_and_preserves_ordinary_city_names(self):
        for location, canonical in (
            ("fl Tampa", "Tampa, fl"), ("FL, Tampa", "Tampa, FL"),
            ("Florida Tampa", "Tampa, Florida"), ("fl St Petersburg", "St Petersburg, fl"),
            ("oh Columbus", "Columbus, oh"), ("Columbus OH", "Columbus OH"),
        ):
            with self.subTest(location=location), mock.patch("weather_lookup._geocode") as geocode:
                cancelled = lambda: False
                weather_lookup._public_place(location, cancelled)
                geocode.assert_called_once_with(canonical, cancelled)
                weather_lookup._LOCATIONS.clear()
        cancelled = lambda: False
        with mock.patch("weather_lookup._geocode",
                        side_effect=[weather_lookup._LocationNotFound(), "ordinary city"]) as geocode:
            self.assertEqual(weather_lookup._public_place("Washington Court House", cancelled), "ordinary city")
            self.assertEqual(geocode.call_args_list, [
                mock.call("Court House, Washington", cancelled), mock.call("Washington Court House", cancelled),
            ])

    def test_state_first_saint_abbreviation_keeps_exact_city_and_state(self):
        def response(url, cancelled):
            name = parse_qs(urlsplit(url).query)["name"][0]
            place = {"name": name if "." in name else name + " Airport",
                     "country_code": "US", "admin1": "Florida", "latitude": 27.8, "longitude": -82.6}
            return {"results": [place]}
        with mock.patch("weather_lookup._json", side_effect=response):
            place = weather_lookup._public_place("fl St Petersburg", lambda: False)
            self.assertEqual(place.name, "St. Petersburg, Florida")

    def test_geocoder_retries_a_transient_failure_and_caches_only_the_location(self):
        latest = dict(OPEN_METEO, current=dict(OPEN_METEO["current"], temperature_2m=35))
        self.respond(URLError("temporary timeout"), GEOCODES, OPEN_METEO, latest)
        self.assertEqual(weather_lookup.lookup("Columbus OH").current.temperature_f, 32)
        self.assertEqual(weather_lookup.lookup("columbus OH").current.temperature_f, 35)
        self.assertEqual(sum("geocoding-api" in url for url in self.urls()), 2)

    def test_zip_45013_uses_provider_name_and_both_unit_systems(self):
        self.respond(ZIP, OPEN_METEO)
        forecast = weather_lookup.lookup("ohio 45013")
        self.assertEqual(self.urls()[0], "https://api.zippopotam.us/us/45013")
        params = parse_qs(urlsplit(self.urls()[1]).query)
        self.assertEqual(params["latitude"], ["39.4361"])
        self.assertEqual(params["longitude"], ["-84.6185"])
        self.assertEqual(params["temperature_unit"], ["fahrenheit"])
        self.assertEqual(params["wind_speed_unit"], ["mph"])
        self.assertEqual(params["timezone"], ["auto"])
        self.assertEqual(forecast.location.name, "Hamilton, OH 45013")
        self.assertEqual(forecast.current.temperature_f, 32)
        self.assertEqual(forecast.current.feels_like_f, 23)
        self.assertEqual(forecast.current.humidity_percent, 80)
        self.assertEqual(forecast.current.wind_direction, "W")
        self.assertEqual(forecast.current.condition, "Light snow")
        answer = weather_lookup.format_forecast(forecast, "Weather today")
        for text in ("32°F (0°C)", "23°F (-5°C)", "41°F (5°C)", "10 mph (16 km/h)", "80%", "[Open-Meteo]"):
            self.assertIn(text, answer)
        self.assertEqual(answer.count("\n- "), 3)
        from dataclasses import replace

        local = weather_lookup.format_forecast(replace(forecast, time_zone="America/New_York"),
                                               "What about tomorrow in Celsius?")
        self.assertIn("Times shown in America/New_York.", local)
        self.assertIn("**Tomorrow**", local)
        self.assertIn("5°C", local)
        self.assertNotIn("°F", local)

    def test_ohio_city_resolution_and_weekend_dates(self):
        for location in ("Columbus OH", "Oxford, Ohio"):
            with self.subTest(location=location):
                self.open.reset_mock()
                self.respond(GEOCODES, OPEN_METEO)
                forecast = weather_lookup.lookup(location)
                city = location.split()[0].rstrip(",")
                params = parse_qs(urlsplit(self.urls()[0]).query)
                self.assertEqual(params["name"], [city])
                self.assertEqual(params["countryCode"], ["US"])
                self.assertEqual(forecast.location.name, f"{city}, Ohio, United States")
                answer = weather_lookup.format_forecast(forecast, "Forecast this weekend")
                self.assertIn("Sat, Dec 26: Light rain", answer)
                self.assertIn("Sun, Dec 27: Rain", answer)
                self.assertIn("Mon, Dec 21: Light snow", answer)

    def test_common_city_requests_resolve_in_the_expected_state(self):
        from orchestrator import _WEATHER

        cases = (
            ("whats the weather in LA", "Los Angeles", "California"),
            ("weather in NYC", "New York", "New York"),
            ("weather in SF", "San Francisco", "California"),
            ("weather in Chicago", "Chicago", "Illinois"),
        )
        for request, city, state in cases:
            with self.subTest(request=request):
                location = _WEATHER.fullmatch(request)["place"]
                other = dict(name=city, admin1="Other State", country_code="US",
                             latitude=1, longitude=2)
                expected = dict(other, admin1=state, latitude=3, longitude=4)
                self.respond({"results": [other, expected]}, OPEN_METEO)
                forecast = weather_lookup.lookup(location)
                self.assertEqual(forecast.location.name, ", ".join(dict.fromkeys((city, state))))
                self.assertEqual(forecast.location.latitude, 3)
                self.assertIn("another city or ZIP code", weather_lookup.format_forecast(forecast, request))

    def test_zip_plus_four_uses_five_digits_and_can_fall_back_to_geocoding(self):
        result = dict(GEOCODES["results"][2], postcodes=["45013"])
        self.respond(TimeoutError(), {"results": [result]}, OPEN_METEO)
        forecast = weather_lookup.lookup("45013-1234")
        self.assertEqual(self.urls()[0], "https://api.zippopotam.us/us/45013")
        self.assertIn("name=45013", self.urls()[1])
        self.assertEqual(forecast.location.country_code, "US")

    def test_nws_fallback_uses_observation_and_12_hour_forecast(self):
        self.respond(ZIP, URLError("timeout"), POINT, PERIODS, STATIONS, OBSERVATION)
        forecast = weather_lookup.lookup("45013")
        self.assertEqual(self.urls()[2], NWS + "/points/39.4361,-84.6185")
        self.assertEqual(self.urls()[-1], NWS + "/stations/KHAO/observations/latest")
        self.assertEqual(forecast.source, "National Weather Service")
        self.assertFalse(forecast.current_is_forecast)
        self.assertEqual(forecast.current.temperature_f, 32)
        self.assertEqual(forecast.current.feels_like_f, 23)
        self.assertAlmostEqual(forecast.current.wind_mph, 10)
        self.assertEqual(forecast.current.humidity_percent, 72)
        self.assertEqual((forecast.days[0].high_f, forecast.days[0].low_f), (40, 27))
        self.assertIn("Overnight: Mostly Clear", weather_lookup.format_forecast(forecast, ""))

    def test_unavailable_observation_uses_labeled_hourly_forecast(self):
        self.respond(ZIP, {"current": {}}, POINT, PERIODS, {"features": []}, HOURLY)
        forecast = weather_lookup.lookup("45013")
        self.assertTrue(forecast.current_is_forecast)
        self.assertIsNone(forecast.current.feels_like_f)
        self.assertEqual(forecast.current.humidity_percent, 73)
        answer = weather_lookup.format_forecast(forecast, "")
        self.assertIn("Latest hourly forecast", answer)
        self.assertIn("Feels like unavailable", answer)

    def test_malformed_or_unavailable_providers_return_actionable_errors(self):
        self.respond(ZIP, b"broken json", TimeoutError())
        with self.assertRaisesRegex(weather_lookup.WeatherError, "Hamilton, OH 45013 is unavailable"):
            weather_lookup.lookup("45013")
        self.assertEqual(self.open.call_count, 3)

    def test_non_us_forecast_failure_does_not_call_nws(self):
        self.respond(GEOCODES, {"error": True})
        with self.assertRaisesRegex(weather_lookup.WeatherError, "Oxford, England"):
            weather_lookup.lookup("Oxford")
        self.assertEqual(self.open.call_count, 2)

    def test_unmatched_location_has_no_forecast_call(self):
        self.respond(GEOCODES)
        with self.assertRaisesRegex(weather_lookup.WeatherError, "couldn't find"):
            weather_lookup.lookup("Oxford, Texas")
        self.assertEqual(self.open.call_count, 1)

    def test_nws_followup_urls_must_stay_on_nws(self):
        self.respond(ZIP, TimeoutError(), {"properties": {"forecast": "https://example.org/forecast"}})
        with self.assertRaises(weather_lookup.WeatherError):
            weather_lookup.lookup("45013")
        self.assertEqual(self.open.call_count, 3)

    def test_cancellation_stops_before_next_request(self):
        self.respond(ZIP)
        stop = mock.Mock(side_effect=[False, True])
        with self.assertRaises(Stopped):
            weather_lookup.lookup("45013", cancelled=stop)
        self.assertEqual(self.open.call_count, 1)
