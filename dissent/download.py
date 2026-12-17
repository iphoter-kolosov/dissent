"""GET-only client with a persistent response cache and bounded retries."""

import hashlib
import json
import os
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from . import FINAL, write_file, write_json

# downloads.regulations.gov answers 403 to non-browser User-Agents (checked 17.12.2026); the API host does not.
BROWSER_UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"

API = "https://api.regulations.gov/v4/"
FINAL_PDF = f"https://www.govinfo.gov/content/pkg/FR-2024-05-07/pdf/{FINAL}.pdf"


class MissingFile(Exception):
    """An attachment that is permanently unavailable."""


def retry_after(value):
    if not value:
        return 0
    try:
        return max(0, int(value))
    except ValueError:
        try:
            return max(0, (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError):
            return 0


class Client:
    def __init__(self, raw, offline=False):
        self.raw = raw
        self.offline = offline
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "Dissent/1.0 (FTC-2023-0007 research)"
        self.key = None if offline else (os.environ.get("REGS_API_KEY") or "DEMO_KEY")
        self.next_request = 0
        self.exhausted = False

    def _pace(self):
        if self.exhausted:
            raise RuntimeError("API quota exhausted. Resume from cache when it resets.")
        if self.key == "DEMO_KEY":
            # Keep rolling counts across restarts without storing any credentials.
            log = self.raw / "demo-requests.json"
            now = time.time()
            times = json.loads(log.read_bytes()) if log.exists() else []
            times = [t for t in times if now - t < 86400]
            if len(times) >= 50 or sum(now - t < 3600 for t in times) >= 30:
                raise RuntimeError("DEMO_KEY quota reached. Resume later or set REGS_API_KEY.")
            return log, times
        # Default api.data.gov GET allowance is 1,000 requests per hour.
        time.sleep(max(0, self.next_request - time.monotonic()))
        self.next_request = time.monotonic() + 3.61

    def _get(self, url, params=None):
        if self.offline:
            raise RuntimeError(f"Offline cache miss: {urlsplit(url).path}")
        api = url.startswith(API)
        host = urlsplit(url).hostname
        headers = {"X-Api-Key": self.key} if api else {"User-Agent": BROWSER_UA}
        for attempt in range(5):
            demo_log = self._pace() if api else None
            delay = 2 ** attempt
            try:
                response = self.session.get(url, params=params, headers=headers,
                                            timeout=(10, 90), allow_redirects=not api)
            except (requests.ConnectionError, requests.Timeout,
                    requests.exceptions.ChunkedEncodingError) as exc:
                reason = type(exc).__name__
            except requests.RequestException as exc:
                # Do not log request headers, including on invalid credentials.
                raise RuntimeError(f"{host} {type(exc).__name__}") from None
            else:
                if demo_log:
                    log, times = demo_log
                    write_json(log, times + [time.time()])
                status = response.status_code
                if status == 200:
                    if api and response.headers.get("X-RateLimit-Remaining") == "0":
                        self.exhausted = True
                    return response.content
                reason = f"HTTP {status}"
                if not api and status in (404, 410):
                    raise MissingFile(reason)
                if status not in (408, 429) and status < 500:
                    break
                delay = max(delay, retry_after(response.headers.get("Retry-After")))
            if attempt == 4:
                break
            if delay > 120:
                raise RuntimeError(f"{host} {reason}. Retry in {delay:.0f} seconds.")
            time.sleep(delay)
        raise RuntimeError(f"{host} {reason}. Rerun to resume from cache.")

    def api_path(self, endpoint, **params):
        # A query identifies a page, including its cursor, independently of the key.
        query = json.dumps(params, sort_keys=True).encode()
        digest = hashlib.sha256(query).hexdigest()[:20]
        return self.raw / f"{endpoint}-{digest}.json"

    def api(self, endpoint, **params):
        path = self.api_path(endpoint, **params)
        if path.exists():
            return json.loads(path.read_bytes())
        body = self._get(API + endpoint, params)
        result = json.loads(body)
        if not isinstance(result.get("data"), (list, dict)):
            raise ValueError(f"Bad API response for {endpoint}")
        write_file(path, body)
        return result

    def file_path(self, url, fmt):
        if url == FINAL_PDF:
            return self.raw / "holdout" / f"{FINAL}.pdf"
        return self.raw / "files" / (hashlib.sha256(url.encode()).hexdigest() + "." + fmt)

    def file(self, url, fmt):
        parts = urlsplit(url)
        if parts.scheme != "https" or parts.hostname not in (
            "downloads.regulations.gov", "www.govinfo.gov", "www.regulations.gov"
        ):
            raise ValueError("Unexpected download host")
        path = self.file_path(url, fmt)
        if path.exists():
            return path
        missing = path.with_suffix(path.suffix + ".missing")
        if missing.exists():
            raise MissingFile(missing.read_text())
        try:
            body = self._get(url)
        except MissingFile as exc:
            write_file(missing, str(exc).encode())
            raise
        signature = b"%PDF-" if fmt == "pdf" else b"PK"
        if signature not in body[:1024]:
            raise ValueError(f"Invalid {fmt} response from {parts.hostname}")
        write_file(path, body)
        return path
