"""Adapt public video catalogs to one footage and file schema."""
import html
import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import PurePosixPath
from urllib.parse import quote, unquote, urlencode, urlparse
from urllib.request import Request, urlopen

SOURCES = {"prelinger": "Prelinger", "archive": "Internet Archive", "loc": "Library of Congress", "nasa": "NASA", "commons": "Wikimedia Commons"}
ARCHIVE_FILTERS = {
    "prelinger": "mediatype:movies AND collection:prelinger",
    "archive": "mediatype:movies AND NOT collection:prelinger",
}
VIDEO = {".mp4", ".mov", ".m4v", ".mpeg", ".mpg", ".avi", ".mkv", ".webm", ".mxf", ".ogv"}


def text(value):
    if isinstance(value, list):
        return " ".join(text(part) for part in value)
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", str(value or ""))).split())


def number(value, fallback=0):
    try:
        return float(value or fallback)
    except (TypeError, ValueError):
        return fallback


def url(value, domain, allowed=None):
    if not isinstance(value, str):
        return ""
    if value.startswith("//"):
        value = "https:" + value
    if value.startswith("http://"):
        value = "https://" + value[7:]
    parsed = urlparse(value)
    host = parsed.hostname or ""
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return ""
    if host != domain and not host.endswith("." + domain):
        return ""
    if allowed and PurePosixPath(parsed.path).suffix.lower() not in allowed:
        return ""
    return value.replace(" ", "%20")


def get(address, params=()):
    if params:
        address += "?" + urlencode(params)
    req = Request(address, headers={"User-Agent": "Afterimage/0.2 (local archive discovery)", "Accept": "application/json"})
    with urlopen(req, timeout=18) as response:
        return json.load(response)


def filename(address):
    return PurePosixPath(urlparse(address).path).name


def file_record(address, original=False, width=0, height=0, size=0, name=""):
    return dict(url=address, name=name or filename(address), original=original,
                width=int(number(width)), height=int(number(height)), size=int(number(size)))


def item(source, identifier, title, page, date, description, rights, rights_url, poster, preview, duration, files):
    files = sorted({f["url"]: f for f in files}.values(),
                   key=lambda f: (f["original"], f["width"] * f["height"], f["size"]), reverse=True)
    return dict(id=f"{source}:{identifier}", source=source, title=text(title) or "Untitled",
                page=page, date=text(date)[:40], description=text(description)[:1200],
                rights=text(rights)[:1200], rights_url=rights_url or page, poster=poster,
                preview=preview, duration=number(duration), files=files)


def archive_detail(hit, expected=None):
    identifier = hit.get("identifier", "")
    if not re.fullmatch(r"[\w.-]{1,200}", identifier) or identifier in {".", ".."}:
        return []
    key = quote(identifier)
    data = get(f"https://archive.org/metadata/{key}")
    meta = data.get("metadata", {})
    collections = meta.get("collection") or []
    source = "prelinger" if "prelinger" in ([collections] if isinstance(collections, str) else collections) else "archive"
    if meta.get("mediatype") != "movies" or (expected and source != expected):
        return []
    if data.get("is_dark") or str(meta.get("access-restricted-item")).lower() in {"true", "1"}:
        return []
    media = []
    for entry in data.get("files", []):
        name = entry.get("name", "")
        if (PurePosixPath(name).suffix.lower() not in VIDEO or
                str(entry.get("private")).lower() in {"true", "1"} or
                any(part in {".", ".."} for part in name.split("/"))):
            continue
        address = f"https://archive.org/download/{key}/{quote(name, safe='/')}"
        record = file_record(address, entry.get("source") == "original", entry.get("width"),
                             entry.get("height"), entry.get("size"), name)
        media.append((record, number(entry.get("length"))))
    web = [pair for pair in media if pair[0]["name"].lower().endswith((".mp4", ".webm"))]
    if not media:
        return []
    longest = max(duration for _, duration in web or media)
    full_versions = [pair for pair in web or media if pair[1] >= longest * .96]
    preview, duration = min(full_versions, key=lambda pair: (
        not pair[0]["name"].lower().endswith(".mp4"), pair[0]["original"],
        pair[0]["width"] or 99999, pair[0]["size"] or 999999999))
    license_url = meta.get("licenseurl", "")
    if isinstance(license_url, list):
        license_url = next(iter(license_url), "")
    license_url = url(license_url, "creativecommons.org") or url(license_url, "archive.org")
    rights = meta.get("rights") or (f"Creative Commons {urlparse(license_url).path.strip('/').replace('/', ' ')}"
                                    if url(license_url, "creativecommons.org") else "")
    return [item(source, identifier, meta.get("title", hit.get("title")),
                 f"https://archive.org/details/{key}", meta.get("date", meta.get("year")),
                 meta.get("description"), rights, license_url, f"https://archive.org/services/img/{key}",
                 preview["url"], duration, [record for record, _ in media])]


def archive_search(queries, budget, page, source="prelinger"):
    def fetch(query, count):
        words = re.findall(r"[\w'-]+", query)[:8]
        phrase = " ".join(words)
        terms = " AND ".join(f'"{word}"' for word in words)
        q = f'{ARCHIVE_FILTERS[source]} AND ("{phrase}" OR ({terms}))'
        result = get("https://archive.org/advancedsearch.php",
                     [("q", q), ("fl[]", "identifier"), ("fl[]", "title"), ("rows", count),
                      ("page", page), ("output", "json")])
        return result.get("response", {}).get("docs", [])

    return search_groups(queries, budget, fetch, archive_id, lambda row: archive_detail(row, source))


def archive_id(row):
    return row.get("identifier")


def walk_files(value):
    if isinstance(value, list):
        for part in value:
            yield from walk_files(part)
    elif isinstance(value, dict):
        yield value


def loc_detail(hit):
    page = url(hit.get("id") or hit.get("url"), "loc.gov")
    if not page or "/item/" not in urlparse(page).path or hit.get("access_restricted"):
        return []
    try:
        data = get(page, [("fo", "json")])
    except (OSError, ValueError):
        data = {}
    meta = data.get("item", {})
    resources = data.get("resources") or hit.get("resources") or []
    if meta.get("access_restricted") or data.get("access_restricted"):
        return []
    rights = meta.get("rights_advisory") or hit.get("rights_advisory") or meta.get("rights")
    if isinstance(rights, dict):
        rights = ""
    identifier = urlparse(page).path.rstrip("/").split("/")[-1]
    out = []
    for index, resource in enumerate(resources):
        if not isinstance(resource, dict):
            continue
        direct = url(resource.get("video"), "loc.gov", VIDEO)
        stream = url(resource.get("video_stream"), "loc.gov", {".m3u8"})
        files = []
        for row in walk_files(resource.get("files", [])):
            address = url(row.get("url"), "loc.gov", VIDEO)
            if address:
                # The public API often describes a viewing copy. Preserve that distinction.
                label = str(row.get("role") or row.get("use") or "").lower()
                files.append(file_record(address, label in {"original", "preservation master"},
                                         row.get("width") or (resource.get("width") if address == direct else None),
                                         row.get("height") or (resource.get("height") if address == direct else None),
                                         row.get("size")))
        if direct and all(f["url"] != direct for f in files):
            files.append(file_record(direct, False, resource.get("width"), resource.get("height")))
        previews = [f["url"] for f in files if f["url"].endswith((".mp4", ".webm"))]
        preview = direct or next(iter(previews), "") or stream or next((f["url"] for f in files), "")
        if not preview:
            continue
        images = hit.get("image_url") or []
        poster = url(resource.get("image") or next(iter(images), ""), "loc.gov")
        title = hit.get("title") or meta.get("title")
        if out:
            title = f"{title} · Part {len(out) + 1}"
        out.append(item("loc", f"{identifier}:{index}", title, page,
                        hit.get("date") or meta.get("date"), meta.get("summary") or hit.get("description"),
                        rights, "", poster, preview, resource.get("duration"), files))
    return out


def loc_search(queries, budget, page):
    def fetch(query, count):
        data = get("https://www.loc.gov/film-and-videos/",
                   [("fo", "json"), ("q", query), ("c", count), ("sp", page)])
        return data.get("results", [])

    return search_groups(queries, budget, fetch, lambda row: row.get("id"), loc_detail)


def nasa_detail(hit):
    fields = (hit.get("data") or [{}])[0]
    identifier = fields.get("nasa_id")
    if not identifier:
        return []
    manifest = get(f"https://images-api.nasa.gov/asset/{quote(identifier, safe='')}")
    files = []
    for row in manifest.get("collection", {}).get("items", []):
        address = url(row.get("href"), "nasa.gov", VIDEO)
        if address:
            name = filename(address)
            version = name.rsplit("~", 1)[-1].rsplit(".", 1)[0].lower()
            record = file_record(address, version == "orig")
            files.append((record, version))
    if not files:
        return []
    order = ["small", "mobile", "medium", "large", "orig"]
    full_versions = [pair for pair in files if pair[1] != "preview"]
    if not full_versions:
        return []
    preview, _ = min(full_versions, key=lambda pair: (not pair[0]["url"].endswith(".mp4"),
                     order.index(pair[1]) if pair[1] in order else len(order)))
    images = [url(row.get("href"), "nasa.gov") for row in hit.get("links", []) if row.get("render") == "image"]
    # NASA manifests identify tiers even when they do not report dimensions.
    reverse = {tier: index for index, tier in enumerate(order)}
    sorted_files = [entry for entry, tier in sorted(files, key=lambda pair: reverse.get(pair[1], -1), reverse=True)]
    return [item("nasa", identifier, fields.get("title"),
                 f"https://images.nasa.gov/details/{quote(identifier, safe='')}", fields.get("date_created", "")[:10],
                 fields.get("description"), "Check NASA’s media usage guidelines and item credit.",
                 "https://www.nasa.gov/nasa-brand-center/images-and-media/", next(iter(images), ""),
                 preview["url"], 0, sorted_files)]


def nasa_search(queries, budget, page):
    def fetch(query, count):
        data = get("https://images-api.nasa.gov/search",
                   [("q", query), ("media_type", "video"), ("page", page), ("page_size", count)])
        return data.get("collection", {}).get("items", [])

    return search_groups(queries, budget, fetch, nasa_id, nasa_detail)


def search_groups(queries, budget, fetch, identity, detail):
    groups, errors = [], []
    count = max(1, (budget + len(queries) - 1) // len(queries))
    with ThreadPoolExecutor(max_workers=2) as pool:
        for task in [pool.submit(fetch, query, count) for query in queries]:
            try:
                groups.append(task.result())
            except (OSError, ValueError) as error:
                errors.append(str(error))
    if not groups and errors:
        raise ValueError(errors[0])
    clips, warning = enrich(groups, count * len(queries), identity, detail)
    return clips, " ".join(part for part in [warning, *errors] if part)


def enrich(groups, budget, identity, expand):
    candidates = {}
    for index in range(max(map(len, groups), default=0)):
        for group in groups:
            if index < len(group):
                row = group[index]
                key = identity(row)
                if key:
                    candidates.setdefault(key, row)
    rows = list(candidates.values())[:budget]
    if not rows:
        return [], ""
    results, failures = [], []
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(expand, row) for row in rows]
        for future in futures:
            try:
                results.extend(future.result())
            except (OSError, ValueError, TypeError, KeyError) as error:
                failures.append(str(error))
    warning = f"{len(failures)} catalog record(s) could not load. {failures[0]}" if failures else ""
    return results, warning


COMMONS = "https://commons.wikimedia.org/w/api.php"


def commons_query(parameters):
    payload = get(COMMONS, [("action", "query"), ("format", "json"), ("formatversion", 2),
                           ("prop", "imageinfo"), ("iiprop", "url|size|mime|extmetadata"),
                           ("iiurlwidth", 320),
                           ("iiextmetadatafilter", "LicenseShortName|LicenseUrl|ImageDescription|Artist|DateTimeOriginal"),
                           *parameters])
    if payload.get("error"):
        raise ValueError(payload["error"].get("info", "Wikimedia Commons search failed."))
    return payload.get("query", {}).get("pages", [])


def commons_detail(page):
    info = (page.get("imageinfo") or [{}])[0]
    asset = url(info.get("url"), "wikimedia.org", VIDEO)
    if not asset or not info.get("mime", "").startswith("video/"):
        return []
    description = url(info.get("descriptionurl"), "wikimedia.org")
    if not description:
        return []
    fields = {key: value.get("value", "") for key, value in info.get("extmetadata", {}).items()}
    rights = " · ".join(part for part in (text(fields.get("LicenseShortName")), text(fields.get("Artist"))) if part)
    license_url = url(fields.get("LicenseUrl"), "creativecommons.org") or description
    title = re.sub(r"^File:|\.[^.]+$", "", page.get("title", ""), flags=re.I)
    return [item("commons", page["pageid"], title, description, fields.get("DateTimeOriginal"),
                 fields.get("ImageDescription"), rights, license_url, url(info.get("thumburl"), "wikimedia.org"),
                 asset, info.get("duration"), [file_record(asset, True, info.get("width"), info.get("height"), info.get("size"))])]


def commons_rows(query, page, count):
    terms = " ".join(re.findall(r"[\w'-]+", query))
    label = f"{terms} filetype:video".strip()
    try:
        rows = commons_query([("generator", "search"), ("gsrnamespace", 6),
                              ("gsrsearch", label), ("gsrlimit", count), ("gsroffset", (page - 1) * count)])
        return sorted(rows, key=lambda row: row.get("index", 0))
    except (OSError, ValueError):
        # REST search can remain available while the Action API search module is busy.
        data = get("https://commons.wikimedia.org/w/rest.php/v1/search/page",
                   [("q", label), ("limit", min(page * count, 100))])
        ids = [row["id"] for row in data.get("pages", [])[(page - 1) * count:page * count]
               if row.get("key", "").startswith("File:")]
        if not ids:
            return []
        rows = commons_query([("pageids", "|".join(map(str, ids)))])
        by_id = {row["pageid"]: row for row in rows if "pageid" in row}
        return [by_id[key] for key in ids if key in by_id]


def commons_search(queries, budget, page):
    return search_groups(queries, budget, lambda query, count: commons_rows(query, page, count),
                         lambda row: row.get("pageid"), commons_detail)


SEARCH = {
    "prelinger": archive_search,
    "archive": lambda queries, budget, page: archive_search(queries, budget, page, "archive"),
    "loc": loc_search,
    "nasa": nasa_search,
    "commons": commons_search,
}


def archive_page(page, count, source="prelinger"):
    payload = get("https://archive.org/advancedsearch.php",
                  [("q", ARCHIVE_FILTERS[source]),
                   ("fl[]", "identifier"), ("fl[]", "title"), ("sort[]", "identifier asc"),
                   ("page", page), ("rows", count), ("output", "json")])
    return payload.get("response", {}).get("docs", [])


def loc_page(page, count):
    payload = get("https://www.loc.gov/film-and-videos/", [("fo", "json"), ("c", count), ("sp", page)])
    return payload.get("results", [])


def nasa_page(page, count):
    payload = get("https://images-api.nasa.gov/search",
                  [("media_type", "video"), ("page", page), ("page_size", count)])
    return payload.get("collection", {}).get("items", [])


def nasa_id(row):
    return (row.get("data") or [{}])[0].get("nasa_id")


BROWSE = {
    "prelinger": (archive_page, archive_id, archive_detail),
    "archive": (lambda page, count: archive_page(page, count, "archive"), archive_id, archive_detail),
    "loc": (loc_page, lambda row: row.get("id"), loc_detail),
    "nasa": (nasa_page, nasa_id, nasa_detail),
    "commons": (lambda page, count: commons_rows("", page, count), lambda row: row.get("pageid"), commons_detail),
}


def browse(source, page, count):
    fetch, identity, detail = BROWSE[source]
    rows = fetch(page, count)
    clips, warning = enrich([rows], count, identity, detail)
    return clips, warning, bool(rows)


def resolve_record(value):
    """Accept source record pages. Resolve media through the source adapter."""
    parsed = urlparse(value.strip())
    if parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in {None, 443}:
        raise ValueError("Use an HTTPS archive item link.")
    path = parsed.path.strip("/").split("/")
    if len(path) != 2:
        raise ValueError("Use an individual archive item page.")
    kind, identifier = path[0], unquote(path[1])
    host = parsed.hostname
    if host in {"archive.org", "www.archive.org"} and kind == "details":
        return archive_detail({"identifier": identifier})
    if host in {"loc.gov", "www.loc.gov"} and kind == "item" and re.fullmatch(r"[\w.-]{1,200}", identifier):
        if identifier in {".", ".."}:
            return []
        return loc_detail({"id": f"https://www.loc.gov/item/{quote(identifier)}/"})
    if host == "commons.wikimedia.org" and kind == "wiki" and identifier.startswith("File:"):
        return [clip for row in commons_query([("titles", identifier)]) for clip in commons_detail(row)]
    if host == "images.nasa.gov" and kind == "details" and identifier and "/" not in identifier:
        payload = get("https://images-api.nasa.gov/search", [("nasa_id", identifier), ("media_type", "video")])
        return next((nasa_detail(row) for row in payload.get("collection", {}).get("items", [])
                     if nasa_id(row) == identifier), [])
    raise ValueError("Use an item link from the Internet Archive, the Library of Congress, NASA or Wikimedia Commons.")


def crawl_page(source, cursor):
    """Return playable records, the provider continuation, and any detail failures."""
    _, identity, detail = BROWSE[source]
    if source == "commons":
        data = get(COMMONS, [("action", "query"), ("format", "json"), ("list", "allimages"),
                            ("ailimit", 250), ("aiprop", "mime"), *cursor.items()])
        rows = data["query"]["allimages"]
        titles = [f"File:{row['name']}" for row in rows if row.get("mime", "").startswith("video/")]
        clips = []
        for offset in range(0, len(titles), 15):
            for row in commons_query([("titles", "|".join(titles[offset:offset + 15]))]):
                clips.extend(commons_detail(row))
        return clips, data.get("continue"), ""
    if source in ARCHIVE_FILTERS:
        query = ARCHIVE_FILTERS[source]
        if last := cursor.get("after"):
            query += f' AND identifier:["{last}" TO *]'
        data = get("https://archive.org/advancedsearch.php",
                   [("q", query), ("fl[]", "identifier"), ("sort[]", "identifier asc"),
                    ("rows", 12), ("output", "json")])
        rows = [row for row in data["response"]["docs"] if row["identifier"] != cursor.get("after")]
        following = {"after": rows[-1]["identifier"]} if rows else None
    elif source == "nasa":
        # Date partitions keep large catalogs below the provider's search-window limit.
        from datetime import date
        year, page = cursor.get("year", 1900), cursor.get("page", 1)
        data = get("https://images-api.nasa.gov/search",
                   [("media_type", "video"), ("year_start", year), ("year_end", year),
                    ("page", page), ("page_size", 12)])
        collection = data["collection"]
        rows = collection["items"]
        total = collection.get("metadata", {}).get("total_hits", 0)
        if not rows and page > 1 and total > (page - 1) * 12:
            raise ValueError(f"NASA stopped returning pages for {year} before its reported total.")
        following = ({"year": year, "page": page + 1} if rows and page * 12 < (total or page * 12 + len(rows))
                     else {"year": year + 1, "page": 1} if year < date.today().year else None)
    else:
        page = cursor.get("page", 1)
        data = get("https://www.loc.gov/film-and-videos/", [("fo", "json"), ("c", 12), ("sp", page)])
        rows = data["results"]
        pagination = data.get("pagination", {})
        last = pagination.get("total") or 0
        if not rows and last and page <= last:
            raise ValueError("Library of Congress stopped returning pages before its reported last page.")
        following = {"page": page + 1} if rows and (not last or page < last) else None
    if following == cursor:
        raise ValueError("Archive repeated its catalog checkpoint.")
    clips, warning = enrich([rows], len(rows), identity, detail)
    return clips, following, warning
