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
CONTACT = os.environ.get("WIKIRACE_CONTACT", "").strip()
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
TIME_LIMIT = 120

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
        arr = []

        current = self.queue.pop_left()

        if self.reverse:
            links = self.get_backlinks(current)
        else:
            links = self.get_links(current)

        for link in links:
            if link not in self.visited:
                self.path[link] = self.path[current] + [link]

                self.visited.add(link)
                arr.append(link)
                self.queue.append_right(link)

        return arr

    def is_exhausted(self):
        return self.queue.get_count() == 0

    def get_path(self, link):
        return self.path[link]

    def get_links(self, page_url):
        """Articles that page_url links to."""
        if page_url is None:
            return []

        params = {
            "action": "query",
            "titles": url_to_title(page_url),
            "prop": "links",
            "plnamespace": "0",
            "pllimit": "max",
        }

        forward_links = []
        for _ in range(MAX_CONTINUE_PAGES):
            data = api_get(params)
            if data is None:
                break

            for page in data.get("query", {}).get("pages", []):
                for link in page.get("links", []):
                    forward_links.append(title_to_url(link["title"]))

            if "continue" in data:
                params.update(data["continue"])
            else:
                break

        return forward_links

    def get_backlinks(self, page_url):
        """Articles that link to page_url."""
        if page_url is None:
            return []

        params = {
            "action": "query",
            "list": "backlinks",
            "bltitle": url_to_title(page_url),
            "bllimit": "max",
            "blnamespace": "0",  # Limit to the main namespace to exclude talk pages, user pages, etc.
        }

        backlinks = []
        for _ in range(MAX_CONTINUE_PAGES):
            data = api_get(params)
            if data is None:
                break

            for link in data.get("query", {}).get("backlinks", []):
                backlinks.append(title_to_url(link["title"]))

            if "continue" in data:
                params.update(data["continue"])
            else:
                break

        return backlinks


def race(start, end, time_limit=TIME_LIMIT):
    """Returns [path_urls, message]. path_urls is empty if no path was found."""
    start_time = time.time()

    start = resolve_page(start)
    if start is None:
        return [[], "Couldn't find the start article on Wikipedia."]
    end = resolve_page(end)
    if end is None:
        return [[], "Couldn't find the target article on Wikipedia."]

    if start == end:
        return [[start], "Start and target are the same article."]

    # initalize two instance of wiki race, one forward and one backward
    reverse = wikiracer(end, start, True)
    forward = wikiracer(start, end, False)

    # 1 = seen by forward search, 0 = seen by reverse search.
    # Seed with the endpoints so a direct link (start -> end) is detected.
    hash = {start: 1, end: 0}
    meeting = None

    while meeting is None:
        if forward.is_exhausted() and reverse.is_exhausted():
            return [[], "No path exists between these articles."]
        if time.time() - start_time > time_limit:
            return [[], f"Gave up after {time_limit} seconds without finding a path."]

        # get list of links
        out1 = reverse.search()

        # add links to hash and identify convergence points
        for link1 in out1:
            if link1 not in hash:
                # 0 for reverse
                hash[link1] = 0
            elif hash[link1] == 1:
                # if value is one it was added by forward and this is thefore a meeting point
                meeting = link1
                break

        if meeting is not None:
            break

        out2 = forward.search()

        for link2 in out2:
            if link2 not in hash:
                # 1 for forward
                hash[link2] = 1
            elif hash[link2] == 0:
                # if value is 0 than it was added by reverse and is therfore a meeting point
                meeting = link2
                break

    end_time = time.time()
    print("Meeting Link: ", meeting)
    left_path = forward.get_path(meeting)
    right_path = reverse.get_path(meeting)

    # right path runs end -> meeting; flip it and drop the duplicate meeting node
    right_path_reversed = right_path[::-1][1:]

    full_path = left_path + right_path_reversed
    clicks = len(full_path) - 1
    message = f"Found a {clicks}-click path in {round(end_time - start_time, 2)} seconds"
    return [full_path, message]
