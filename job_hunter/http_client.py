from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Optional

import aiohttp

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
}

RETRYABLE_STATUSES = {429, 500, 502, 503, 504}


@dataclass
class FetchResult:
    ok: bool
    url: str
    final_url: str = ""
    status: Optional[int] = None
    text: str = ""
    content: bytes = b""
    content_type: str = ""
    error: Optional[str] = None


class HttpClient:
    """Shared async HTTP client with retries, timeouts, and concurrency control."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        max_concurrency: int = 10,
        timeout_seconds: int = 20,
        max_retries: int = 2,
    ) -> None:
        self.session = session
        self._sem = asyncio.Semaphore(max_concurrency)
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries

    async def fetch_text(self, url: str, timeout: Optional[int] = None) -> FetchResult:
        return await self._fetch(url, binary=False, timeout=timeout or self.timeout_seconds)

    async def post_form(
        self,
        url: str,
        data: dict[str, str],
        timeout: Optional[int] = None,
    ) -> FetchResult:
        last_error: Optional[str] = None
        last_status: Optional[int] = None
        for attempt in range(self.max_retries + 1):
            try:
                async with self._sem:
                    async with self.session.post(
                        url,
                        data=data,
                        headers=DEFAULT_HEADERS,
                        timeout=aiohttp.ClientTimeout(total=timeout or self.timeout_seconds),
                        allow_redirects=True,
                    ) as resp:
                        last_status = resp.status
                        if resp.status in RETRYABLE_STATUSES and attempt < self.max_retries:
                            await asyncio.sleep(1.5 * (attempt + 1))
                            continue
                        if resp.status >= 400:
                            return FetchResult(
                                ok=False,
                                url=url,
                                final_url=str(resp.url),
                                status=resp.status,
                                error=f"HTTP {resp.status}",
                            )
                        raw = await resp.read()
                        encoding = resp.charset or "utf-8"
                        text = raw.decode(encoding, errors="replace")
                        return FetchResult(
                            ok=True,
                            url=url,
                            final_url=str(resp.url),
                            status=resp.status,
                            text=text,
                            content=raw,
                            content_type=resp.headers.get("Content-Type", ""),
                        )
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                break
        return FetchResult(ok=False, url=url, status=last_status, error=last_error or "Unknown POST error")

    async def fetch_bytes(
        self,
        url: str,
        timeout: Optional[int] = None,
        max_bytes: int = 6 * 1024 * 1024,
    ) -> FetchResult:
        return await self._fetch(
            url,
            binary=True,
            timeout=timeout or self.timeout_seconds,
            max_bytes=max_bytes,
        )

    async def _fetch(
        self,
        url: str,
        binary: bool,
        timeout: int,
        max_bytes: Optional[int] = None,
    ) -> FetchResult:
        last_error: Optional[str] = None
        last_status: Optional[int] = None

        for attempt in range(self.max_retries + 1):
            try:
                async with self._sem:
                    async with self.session.get(
                        url,
                        headers=DEFAULT_HEADERS,
                        timeout=aiohttp.ClientTimeout(total=timeout),
                        allow_redirects=True,
                    ) as resp:
                        last_status = resp.status
                        content_type = resp.headers.get("Content-Type", "")
                        final_url = str(resp.url)

                        if resp.status in RETRYABLE_STATUSES and attempt < self.max_retries:
                            delay = 1.5 * (attempt + 1)
                            await asyncio.sleep(delay)
                            continue

                        if resp.status >= 400:
                            return FetchResult(
                                ok=False,
                                url=url,
                                final_url=final_url,
                                status=resp.status,
                                content_type=content_type,
                                error=f"HTTP {resp.status}",
                            )

                        if binary:
                            cl = resp.headers.get("Content-Length")
                            if max_bytes and cl and cl.isdigit() and int(cl) > max_bytes:
                                return FetchResult(
                                    ok=False,
                                    url=url,
                                    final_url=final_url,
                                    status=resp.status,
                                    content_type=content_type,
                                    error=f"File too large ({int(cl)} bytes > {max_bytes})",
                                )
                            data = await resp.read()
                            if max_bytes and len(data) > max_bytes:
                                return FetchResult(
                                    ok=False,
                                    url=url,
                                    final_url=final_url,
                                    status=resp.status,
                                    content_type=content_type,
                                    error=f"File too large ({len(data)} bytes > {max_bytes})",
                                )
                            return FetchResult(
                                ok=True,
                                url=url,
                                final_url=final_url,
                                status=resp.status,
                                content=data,
                                content_type=content_type,
                            )

                        raw = await resp.read()
                        encoding = resp.charset
                        if not encoding:
                            # Detect <meta charset=...> / Content-Type meta for legacy ISO-8859-2 / Windows-1250 BIPs
                            head_ascii = raw[:4096].decode("ascii", errors="ignore")
                            m = None
                            import re as _re
                            m = _re.search(r'charset=["\']?([a-zA-Z0-9_-]+)', head_ascii, _re.I)
                            encoding = m.group(1) if m else "utf-8"
                        try:
                            text = raw.decode(encoding, errors="replace")
                        except LookupError:
                            text = raw.decode("utf-8", errors="replace")
                        return FetchResult(
                            ok=True,
                            url=url,
                            final_url=final_url,
                            status=resp.status,
                            text=text,
                            content=raw,
                            content_type=content_type,
                        )
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                if attempt < self.max_retries:
                    await asyncio.sleep(1.5 * (attempt + 1))
                    continue
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                break

        return FetchResult(
            ok=False,
            url=url,
            status=last_status,
            error=last_error or "Unknown fetch error",
        )
