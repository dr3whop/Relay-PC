"""Optional, bounded Wikimedia photos for a worker's existing public research."""
from dataclasses import dataclass
from html import unescape
import json
import os
import re
from time import monotonic
from urllib.parse import unquote, urlencode, urlsplit

import image_drop
from model import Stopped
import presentation_media
import web_lookup
import web_pages


@dataclass(frozen=True)
class Photo(presentation_media.Picture):
    credit: str
    url: str
    license: str
    license_url: str


_PRIVATE = re.compile(
    r"\b(?:my|our|me|your|private|secret|personal|password|token|client|inbox|chat|files?|"
    r"attachments?|clipboard|directory|folder|notes?|contacts?|address|offline|account|phone|"
    r"login|home|local|internal|patient|email|meeting|invoice|employee|api key|confidential)\b"
    r"|\d{6}|[\w-]{35}", re.I)
_FILLER = set(("would could should whether possible possibility feasibility might people humans human "
               "live living survive life some about detailed analysis study research overview explain "
               "look into tell public information prospects future potential").split())
_EXCLUDE = re.compile(
    r"\b(?:logo|poster|map|diagram|drawing|painting|illustration|concept|artist.s|model|chart|"
    r"simulation|rendering|fictional|terraformed|composite art|flag|screenshot|prototype|collage|"
    r"generated|nsfw|nude|nudity|pornographic|slain|dead|killed|gore|bloody|carcass|prey)\b", re.I)
_IMAGE = re.compile(
    r"https://(?:upload|thumb)\.wikimedia\.org/wikipedia/commons/(thumb/)?"
    r"([0-9a-f])/\2[0-9a-f]/([^/?#]+[.](?:jpg|jpeg|png))(?:/1280px-\3)?", re.I)
_PAGE = re.compile(r"https://commons\.wikimedia\.org/wiki/Special:Redirect/page/([1-9][0-9]{0,10})")


def _subject(subject, sources):
    """Only words from the public query go to the providers. Evidence stays local."""
    topic = web_lookup._topic(subject)
    if (len(topic) > 180 or not re.fullmatch(r"[\w '’\-]+", topic) or _PRIVATE.search(topic)
            or not isinstance(sources, (list, tuple))):
        return "", set()
    evidence = set()
    support = []
    for row in sources[:10]:
        if isinstance(row, dict) and web_pages.allowed(row.get("url")):
            passage = set()
            for key in ("title", "snippet"):
                if isinstance(row.get(key), str):
                    passage.update(web_lookup._terms(row[key][:1800]))
            evidence.update(passage)
            if row.get("kind")=="page":
                support.append(passage)
    words = [word for word in topic.split() if len(word) > 2 and word.casefold() not in _FILLER
             and web_lookup._terms(word) & evidence]
    # A whole question often names no gallery. Keep a shared subject phrase
    # when both sources support its leading words but only one uses the tail.
    # No new term can come from an excerpt. Preserve qualifiers and numbers.
    if len(words)>=3 and len(support)>=2 and topic.lower().startswith("how ") and words[-1].isalpha():
        prefix=web_lookup._terms(" ".join(words[:-1]))
        tail=web_lookup._terms(words[-1])
        if (len(prefix)>=2 and sum(prefix<=terms for terms in support)>=2
                and sum(bool(tail & terms) for terms in support)==1):
            words.pop()
    return " ".join(words[:4]), evidence


def _queries(topic):
    params = dict(action="query", format="json", formatversion=2, prop="imageinfo",
                  iiprop="url|size|mime|extmetadata", iiurlwidth=1280,
                  iiextmetadatafilter="Artist|LicenseShortName|LicenseUrl|ImageDescription|Restrictions|"
                                      "Attribution|Categories|Permission|Copyrighted")
    # Article galleries reduce ambiguity. Commons also handles non-article queries.
    return (
        "https://en.wikipedia.org/w/api.php?" + urlencode(dict(
            params, generator="images", titles=topic, gimlimit=50, redirects=1)),
        "https://commons.wikimedia.org/w/api.php?" + urlencode(dict(
            params, generator="search", gsrsearch=topic + " filetype:bitmap", gsrnamespace=6, gsrlimit=14)),
    )


def _query(url, remaining):
    text, _ = web_pages._get(url, remaining, ("application/json",))
    try:
        rows = json.loads(text)["query"]["pages"]
    except (KeyError, TypeError, ValueError, RecursionError):
        return []
    return rows[:50] if isinstance(rows, list) else []


def _field(meta, key):
    value = meta.get(key, {}).get("value", "")
    if not isinstance(value, str) or len(value) > 12000:
        raise ValueError()
    return " ".join(unescape(re.sub(r"<[^>]{1,2000}>", " ", value)).split())


def _license(meta):
    label = _field(meta, "LicenseShortName")
    # A single short label can omit a second work's terms or special permissions.
    categories = _field(meta, "Categories")
    if (_field(meta, "Restrictions") or _field(meta, "Permission")
            or re.search(r"\b(?:cc[- ]by[- ](?:sa|nc|nd)|gfdl|non[- ]?commercial|share[- ]?alike|"
                         r"no derivatives|copyright violations|deletion requests|AI[- ]generated)\b",
                         categories, re.I)):
        raise ValueError()
    if label == "Public domain" and _field(meta, "Copyrighted").casefold() != "true":
        return label, "https://commons.wikimedia.org/wiki/Commons:Public_domain"
    if label == "CC0":
        url = "https://creativecommons.org/publicdomain/zero/1.0/"
    elif match := re.fullmatch(r"CC BY (1\.0|2\.0|2\.5|3\.0|4\.0)", label):
        url = f"https://creativecommons.org/licenses/by/{match[1]}/"
    else:
        raise ValueError()
    declared = _field(meta, "LicenseUrl").replace("http://", "https://", 1)
    if declared not in (url, url.rstrip("/"), url + "deed.en"):
        raise ValueError()
    return label, url


def _candidate(row, terms, evidence, article):
    info = row["imageinfo"][0]
    meta = info["extmetadata"]
    page = _PAGE.fullmatch(info["descriptionshorturl"])
    if not page or info["mime"] not in ("image/jpeg", "image/png"):
        return
    license_name, license_url = _license(meta)
    credit = _field(meta, "Attribution") or _field(meta, "Artist")
    title = row["title"].removeprefix("File:").rsplit(".", 1)[0].replace("_", " ")
    if (not credit or not title or len(credit) > 150 or len(title) > 140
            or re.search(r"\b(?:unknown|anonymous)\b", credit, re.I)
            or not (credit + title).isprintable() or re.search(r"[<>@]|://", credit + title)
            or web_lookup._PRIVATE.search(credit + " " + title)):
        return
    description = _field(meta, "ImageDescription")[:450]
    words = web_lookup._terms(title + " " + description)
    if (len(words & terms) < min(2, len(terms)) or _EXCLUDE.search(title + " " + description)
            or not article and not terms & web_lookup._terms(title)):
        return
    width, height = info["width"], info["height"]
    if not (type(width) is type(height) is int and width >= 960 and height >= 540
            and 0.92 <= width / height <= 2.2):
        return
    # Ignore tracking parameters. The raster must name the same Commons file.
    remote = info.get("thumburl", info["url"]) if width > 1280 else info["url"]
    url = remote.split("?", 1)[0]
    match = _IMAGE.fullmatch(url)
    if (not match or not web_pages.allowed(url) or bool(match[1]) != ("/1280px-" in url)
            or re.search(r"[/\\?#]", unquote(match[3]))
            or unquote(match[3]).replace("_", " ") != row["title"].removeprefix("File:").replace("_", " ")):
        return
    score = (4 * article + 3 * len(web_lookup._terms(title) & terms) + min(6, len(words & evidence))
             + (width >= 1280) + (license_name == "Public domain"))
    title = re.sub(r"(?:-no text| \([0-9]{9,}\))$", "", title, flags=re.I) or title
    if " " not in title and title.count("-") >= 2:
        title = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", title.replace("-", " "))
    return score, url, dict(credit=credit, alt=title, url="https://commons.wikimedia.org/?curid=" + page[1],
                            license=license_name, license_url=license_url)


def _download(url, remaining):
    if not image_drop._SLOTS.acquire(blocking=False):
        return
    try:
        name, raw = image_drop._download(urlsplit(url), remaining)
        remaining()
        ext = os.path.splitext(name)[1]
        if ext not in (".png", ".jpg"):
            return
        picture = presentation_media.from_bytes(raw, ext, 1)
        remaining()
        if picture.width >= 960 and picture.height >= 540 and 0.92 <= picture.width / picture.height <= 2.2:
            return picture
    finally:
        image_drop._SLOTS.release()


def acquire(subject, sources, cancelled) -> tuple[Photo, ...]:
    """Best effort within one deadline. Never send source text, model output or user URLs."""
    if cancelled():
        raise Stopped()
    if os.getenv("RELAY_OFFLINE") == "1":
        return ()
    try:
        topic, evidence = _subject(subject, sources)
    except ValueError:
        return ()
    if not topic:
        return ()
    start = monotonic()
    terms = web_lookup._terms(topic)
    queries = _queries(topic)
    photos = []
    try:
        pages = web_pages._bounded((url for url in queries if web_pages.allowed(url)),
                                   _query, cancelled, start + 4)
        choices = []
        for origin, rows in pages.items():
            for row in rows:
                try:
                    choice = _candidate(row, terms, evidence, origin == queries[0])
                except (KeyError, TypeError, ValueError, AttributeError, IndexError):
                    continue
                if choice:
                    choices.append(choice)
        picked = {}
        pages_seen = set()
        for _, url, details in sorted(choices, key=lambda item: -item[0]):
            if details["url"] not in pages_seen and url not in picked:
                picked[url] = details
                pages_seen.add(details["url"])
            if len(picked) == 4:
                break
        urls = list(picked)
        while urls and len(photos) < 2:
            batch = urls[:2]
            urls = urls[2:]
            images = web_pages._bounded(batch, _download, cancelled, start + 10)
            for url, image in images.items():
                if not any(p.data == image.data for p in photos):
                    photos.append(Photo(image.data, image.width, image.height, **picked[url]))
                if len(photos) == 2:
                    break
    except ValueError:
        return ()
    return tuple(photos)
