import time

import requests


class CarrierAPIError(RuntimeError):
    pass


class CarrierClient:
    def __init__(
        self,
        base_url,
        token,
        timeout_seconds=10,
        page_size=500,
        max_retries=3,
        logger=None,
    ):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.page_size = page_size
        self.max_retries = max_retries
        self.logger = logger
        self.retry_count = 0
        self.rate_limit_status_count = 0
        self.session = requests.Session()
        self.session.headers.update({"Authorization": f"Bearer {token}"})

    def _get(self, path, params=None, authenticated=True):
        url = f"{self.base_url}{path}"
        last_error = None
        for attempt in range(1, max(1, self.max_retries) + 1):
            try:
                headers = None
                if not authenticated:
                    headers = {"Authorization": ""}
                response = self.session.get(
                    url, params=params, timeout=self.timeout_seconds, headers=headers
                )
            except requests.RequestException as exc:
                last_error = CarrierAPIError(f"request failed for {path}: {type(exc).__name__}")
                if attempt < self.max_retries:
                    time.sleep(0.25 * attempt)
                    continue
                raise last_error from exc
            if response.status_code in (401, 403):
                raise CarrierAPIError(f"carrier API rejected credentials for {path}: {response.status_code}")
            if response.status_code == 429:
                self.rate_limit_status_count += 1
                retry_after = 1.0
                header = response.headers.get("Retry-After")
                if header:
                    try:
                        retry_after = max(0.1, float(header))
                    except ValueError:
                        retry_after = 1.0
                if self.logger is not None:
                    self.logger.warning(
                        "carrier_api_retry",
                        "carrier API returned 429; retrying after backoff",
                        {
                            "path": path,
                            "attempt": attempt,
                            "max_retries": self.max_retries,
                            "status_code": 429,
                            "retry_after_seconds": retry_after,
                        },
                    )
                if attempt < self.max_retries:
                    self.retry_count += 1
                    time.sleep(min(retry_after, 5.0))
                    continue
                raise CarrierAPIError(
                    f"carrier API rate limited request for {path} after retries: 429"
                )
            if response.status_code >= 500:
                last_error = CarrierAPIError(f"carrier API server error for {path}: {response.status_code}")
                if attempt < self.max_retries:
                    time.sleep(0.25 * attempt)
                    continue
                raise last_error
            if response.status_code >= 400:
                raise CarrierAPIError(f"carrier API request failed for {path}: {response.status_code}")
            try:
                return response.json()
            except ValueError as exc:
                raise CarrierAPIError(f"carrier API returned non-JSON for {path}") from exc
        raise last_error or CarrierAPIError(f"carrier API request failed for {path}")

    def health(self):
        return self._get("/health", authenticated=False)

    def _fetch_all(self, path):
        cursor = 0
        items = []
        pages = 0
        while True:
            payload = self._get(path, params={"cursor": cursor, "limit": self.page_size})
            items.extend(payload.get("items", []))
            pages += 1
            next_cursor = payload.get("next_cursor")
            if next_cursor is None:
                break
            cursor = int(next_cursor)
            if pages > 5000:
                raise CarrierAPIError(f"pagination limit exceeded for {path}")
        return items

    def fetch_shipments(self):
        return self._fetch_all("/v1/shipments")

    def fetch_scans(self):
        return self._fetch_all("/v1/scans")
