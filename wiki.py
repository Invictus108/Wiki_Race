import requests
import os
import time
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
import urllib.parse

class deque:
    def __init__(self, size):
        self.forward = 0
        self.size = size
        self.deque = [None] * size
        self.count = 0

    def append_left(self, element):
        if self.count >= self.size:
            self.alloc()
        self.forward = (self.forward - 1) % self.size
        self.deque[self.forward] = element
        self.count += 1

    def append_right(self, element):
        if self.count >= self.size:
            self.alloc()
        index = (self.count + self.forward) % self.size
        self.deque[index] = element
        self.count += 1

    def pop_left(self):
        if self.count == 0:
            return None
        value = self.deque[self.forward]
        self.forward = (self.forward + 1) % self.size
        self.count -= 1
        if self.count < self.size // 2 and self.size > 1:
            self.free()
        return value


    def pop_right(self):
        if self.count == 0:
            return None
        value = self.deque[(self.forward + self.count - 1) % self.size]
        self.count -= 1
        if self.count < self.size // 2 and self.size > 1:
            self.free()
        return value
    
    def peek_left(self):
        if self.count == 0:
            return None
        return self.deque[self.forward]

    def peek_right(self):
        if self.count == 0:
            return None
        return self.deque[(self.forward + self.count - 1) % self.size]
        

    def get_count(self):
        return self.count

    def alloc(self):
        new_size = self.size * 2
        tmp = [None] * new_size
        # Reorder elements starting from self.forward
        for i in range(self.count):
            tmp[i] = self.deque[(self.forward + i) % self.size]
        self.deque = tmp
        self.forward = 0  # Reset forward
        self.size = new_size

    def free(self):
        new_size = max(self.size // 2, 1)  # Prevent reducing size to 0
        tmp = [None] * new_size
        for i in range(self.count):
            tmp[i] = self.deque[(self.forward + i) % self.size]
        self.deque = tmp
        self.forward = 0  # Reset forward
        self.size = new_size


# ---------------------------------------------------------------------------
# Wikipedia API helpers
# ---------------------------------------------------------------------------

LANG = "en"
API_URL = f"https://{LANG}.wikipedia.org/w/api.php"
WIKI_PREFIX = f"https://{LANG}.wikipedia.org/wiki/"

# Wikimedia rejects requests (HTTP 403) that don't send a descriptive User-Agent,
# and clients whose User-Agent has no contact info are limited to ~10 requests/min.
# Set WIKIRACE_CONTACT to a URL or email (e.g. your GitHub repo) to get the
# normal 200 requests/min limit.
# See https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits
CONTACT = os.environ.get("WIKIRACE_CONTACT", "https://github.com/Invictus108/Wiki_Race").strip()
USER_AGENT = (
    f"WikiRace/1.0 ({CONTACT}) python-requests/{requests.__version__}"
    if CONTACT
    else f"WikiRace/1.0 python-requests/{requests.__version__}"
)

# Stay safely under 200 requests/min
MIN_REQUEST_INTERVAL = 0.35

# Cap on how many continuation pages (500 links each) we fetch for a single
# article. Hugely linked pages (e.g. "United States" has 1M+ backlinks) would
# otherwise take thousands of requests before the search could move on.
MAX_CONTINUE_PAGES = 20

# Give up on a race after this many seconds
TIME_LIMIT = 600

# After the first meeting point, keep searching briefly to collect alternative
# routes for the graph view.
MAX_PATHS = 8
EXTRA_SECONDS = 10
EXTRA_EXPANSIONS = 6

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": USER_AGENT, "Accept-Encoding": "gzip"})


_last_request = 0.0


def _retry_after(response, default):
    """Parse a Retry-After header (seconds or HTTP date)."""
    value = response.headers.get("Retry-After")
    if not value:
        return default
    try:
        return max(float(value), 1)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
            return max((when - datetime.now(timezone.utc)).total_seconds(), 1)
        except (TypeError, ValueError):
            return default


def api_get(params, retries=4):
    """GET the MediaWiki API and return parsed JSON, or None on failure.
    Throttles requests and retries with backoff on rate limiting / server errors."""
    global _last_request
    params = {**params, "format": "json", "formatversion": "2"}
    delay = 5
    for _ in range(retries):
        wait = MIN_REQUEST_INTERVAL - (time.time() - _last_request)
        if wait > 0:
            time.sleep(wait)
        _last_request = time.time()

        try:
            response = SESSION.get(API_URL, params=params, timeout=15)
        except requests.RequestException as e:
            print(f"Request error: {e}")
            time.sleep(delay)
            delay *= 2
            continue

        if response.status_code in (429, 503) or response.status_code >= 500:
            pause = _retry_after(response, delay)
            print(f"Rate limited / server busy ({response.status_code}); waiting {pause:.0f}s")
            time.sleep(pause)
            delay *= 2
            continue

        try:
            data = response.json()
        except ValueError:
            print(f"Failed to decode JSON. Status: {response.status_code}, Content: {response.text[:200]}")
            return None

        if "error" in data:
            print(f"API error: {data['error']}")
            return None
        return data
    return None


def title_to_url(title):
    return WIKI_PREFIX + urllib.parse.quote(title.replace(" ", "_"))


def url_to_title(url):
    """Turn a wiki URL (or plain title) into a human readable title."""
    title = url.split("/wiki/", 1)[-1] if "/wiki/" in url else url
    title = title.split("#", 1)[0].split("?", 1)[0]
    return urllib.parse.unquote(title).replace("_", " ").strip()


def resolve_page(user_input):
    """Accept a title or Wikipedia URL, follow redirects, and return the
    canonical article URL, or None if the article doesn't exist."""
    if not user_input or not user_input.strip():
        return None
    title = url_to_title(user_input.strip())
    data = api_get({"action": "query", "titles": title, "redirects": "1"})
    if data is None:
        return None
    pages = data.get("query", {}).get("pages", [])
    if not pages or pages[0].get("missing") or pages[0].get("invalid"):
        return None
    return title_to_url(pages[0]["title"])


class wikiracer:
    def __init__(self, start, end, reverse):
        self.start = start
        self.end = end

        # set deque and initialize with starting node
        self.queue = deque(10)
        self.queue.append_right(self.start)

        # set to check whether a links been visited
        self.visited = {self.start}

        # hash table for path reconstrution
        self.path = {self.start: [self.start]}

        self.reverse = reverse
        self.id = "Reverse" if self.reverse else "Forward"


    def search(self):
        """Expand the next node in the queue. Yields the newly discovered links
        one API page (up to 500 links) at a time, so the caller can check for a
        meeting point without waiting for every page of a heavily linked article."""
        current = self.queue.pop_left()

        if self.reverse:
            pages = self.get_backlinks(current)
        else:
            pages = self.get_links(current)

        for links in pages:
            arr = []
            for link in links:
                if link not in self.visited:
                    self.path[link] = self.path[current] + [link]

                    self.visited.add(link)
                    arr.append(link)
                    self.queue.append_right(link)
            yield arr

    def is_exhausted(self):
        return self.queue.get_count() == 0

    def get_path(self, link):
        return self.path[link]

    def get_links(self, page_url):
        """Articles that page_url links to, yielded one API page at a time."""
        if page_url is None:
            return

        params = {
            "action": "query",
            "titles": url_to_title(page_url),
            "prop": "links",
            "plnamespace": "0",
            "pllimit": "max",
        }

        for _ in range(MAX_CONTINUE_PAGES):
            data = api_get(params)
            if data is None:
                return

            forward_links = []
            for page in data.get("query", {}).get("pages", []):
                for link in page.get("links", []):
                    forward_links.append(title_to_url(link["title"]))
            yield forward_links

            if "continue" not in data:
                return
            params.update(data["continue"])

    def get_backlinks(self, page_url):
        """Articles that link to page_url, yielded one API page at a time."""
        if page_url is None:
            return

        params = {
            "action": "query",
            "list": "backlinks",
            "bltitle": url_to_title(page_url),
            "bllimit": "max",
            "blnamespace": "0",  # Limit to the main namespace to exclude talk pages, user pages, etc.
        }

        for _ in range(MAX_CONTINUE_PAGES):
            data = api_get(params)
            if data is None:
                return

            backlinks = [title_to_url(link["title"]) for link in data.get("query", {}).get("backlinks", [])]
            yield backlinks

            if "continue" not in data:
                return
            params.update(data["continue"])


def race(start, end, time_limit=TIME_LIMIT, progress=None, advanced=False,
         duration=30, max_extra_clicks=1, max_routes=500, should_stop=None):
    """Returns [path_urls, message, all_paths, meet_indexes]. path_urls is the
    shortest path found (empty if none); all_paths holds the routes found,
    shortest first; meet_indexes[i] is where route i's forward half (from the
    start) joins its backward half (from the target).

    progress:    optional callback, called with a dict of stats as the search runs.
    advanced:    keep searching for `duration` seconds (instead of stopping shortly
                 after the first meeting point) and return every route found.
    max_extra_clicks: in advanced mode, keep routes up to this many clicks longer
                 than the shortest one.
    max_routes:  in advanced mode, stop once this many meeting points are found.
    should_stop: optional callable; returning True ends the search early and
                 returns whatever has been found so far."""
    start_time = time.time()
    stopped = False

    def report(status, **extra):
        if progress:
            progress({"status": status, "elapsed": round(time.time() - start_time, 1), **extra})

    report("Looking up articles")
    start = resolve_page(start)
    if start is None:
        return [[], "Couldn't find the start article on Wikipedia.", [], []]
    end = resolve_page(end)
    if end is None:
        return [[], "Couldn't find the target article on Wikipedia.", [], []]

    if start == end:
        return [[start], "Start and target are the same article.", [[start]], [0]]

    # initalize two instance of wiki race, one forward and one backward
    reverse = wikiracer(end, start, True)
    forward = wikiracer(start, end, False)

    # 1 = seen by forward search, 0 = seen by reverse search.
    # Seed with the endpoints so a direct link (start -> end) is detected.
    hash = {start: 1, end: 0}
    meetings = []      # every article where the two searches touched
    expanded = [0, 0]  # pages expanded by reverse, forward
    first_meeting_time = None
    expansions_since_meeting = 0
    search_start = time.time()

    def user_stopped():
        nonlocal stopped
        if should_stop and should_stop():
            stopped = True
        return stopped

    def enough_paths():
        if user_stopped():
            return True
        if first_meeting_time is None:
            return False
        if advanced:
            return time.time() - search_start > duration or len(meetings) >= max_routes
        return (len(meetings) >= MAX_PATHS * 3
                or time.time() - first_meeting_time > EXTRA_SECONDS
                or expansions_since_meeting > EXTRA_EXPANSIONS)

    def expand(racer, side):
        """Run one search step for a side, recording every meeting point found.
        side: 0 = reverse, 1 = forward."""
        nonlocal first_meeting_time
        expanded[side] += 1
        current = racer.queue.peek_left()
        if advanced:
            label = "Mapping the link graph"
        elif first_meeting_time:
            label = "Collecting alternative routes"
        else:
            label = "Backward" if side == 0 else "Forward"
        report(f"{label}: {url_to_title(current)}", explored=sum(expanded), seen=len(hash),
               routes=len(meetings), remaining=max(0, round(duration - (time.time() - search_start))) if advanced else None)
        for batch in racer.search():
            for link in batch:
                if link not in hash:
                    hash[link] = side
                elif hash[link] != side:
                    # seen by the other side -> meeting point
                    meetings.append(link)
            if meetings and first_meeting_time is None:
                first_meeting_time = time.time()
            if enough_paths() or time.time() - start_time > time_limit:
                return

    while True:
        if user_stopped():
            if meetings:
                break
            return [[], "Search stopped before any path was found.", [], []]
        if meetings and enough_paths():
            break
        if forward.is_exhausted() and reverse.is_exhausted():
            if meetings:
                break
            return [[], "No path exists between these articles.", [], []]
        if time.time() - start_time > max(time_limit, duration + 60 if advanced else 0):
            if meetings:
                break
            return [[], f"Gave up after {round(time.time() - start_time)} seconds without finding a path.", [], []]

        if first_meeting_time is not None:
            expansions_since_meeting += 1
        if not reverse.is_exhausted():
            expand(reverse, 0)
        if not (meetings and enough_paths()) and not forward.is_exhausted():
            if first_meeting_time is not None:
                expansions_since_meeting += 1
            expand(forward, 1)

    end_time = time.time()

    def build_path(meeting):
        left_path = forward.get_path(meeting)
        right_path = reverse.get_path(meeting)
        # right path runs end -> meeting; flip it and drop the duplicate meeting node
        return left_path + right_path[::-1][1:]

    unique = {}
    for m in meetings:
        path = build_path(m)
        unique.setdefault(tuple(path), (path, len(forward.get_path(m)) - 1))
    routes = sorted(unique.values(), key=lambda r: len(r[0]))
    shortest = len(routes[0][0])
    if advanced:
        routes = [r for r in routes if len(r[0]) <= shortest + max_extra_clicks][:max_routes]
    else:
        # keep routes no more than one click longer than the best
        routes = [r for r in routes if len(r[0]) <= shortest + 1][:MAX_PATHS]
    all_paths = [r[0] for r in routes]
    meet_indexes = [r[1] for r in routes]
    print(f"Found {len(all_paths)} routes from {len(meetings)} meeting points")

    full_path = all_paths[0]
    clicks = len(full_path) - 1
    message = f"Found a {clicks}-click path in {round(end_time - start_time, 2)} seconds"
    if advanced:
        message = (f"Mapped {len(all_paths)} route{'s' if len(all_paths) != 1 else ''} in "
                   f"{round(end_time - start_time, 1)} seconds — shortest is {clicks} click{'s' if clicks != 1 else ''}")
        if stopped:
            message += " (stopped early)"
    elif len(all_paths) > 1:
        message += f" (plus {len(all_paths) - 1} alternative route{'s' if len(all_paths) > 2 else ''})"
    return [full_path, message, all_paths, meet_indexes]
