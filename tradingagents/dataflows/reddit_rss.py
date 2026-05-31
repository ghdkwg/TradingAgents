"""Reddit RSS fallback fetcher for ticker-specific discussion posts.

This module intentionally leaves ``tradingagents.dataflows.reddit`` unchanged.
It first calls the existing JSON Reddit fetcher; if that returns the usual
"no posts found" placeholder, this module tries Reddit's public search RSS
feeds and formats the result using the same plaintext shape expected by the
sentiment analyst.

RSS keeps Reddit as a source without API keys, but it does not expose upvote
score or comment count metadata.
"""

from __future__ import annotations

import html
import logging
import re
import time
from dataclasses import dataclass
from typing import Iterable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree import ElementTree

from tradingagents.dataflows.reddit import (
    DEFAULT_SUBREDDITS,
    fetch_reddit_posts as fetch_json_reddit_posts,
)

logger = logging.getLogger(__name__)

_RSS_APIS = (
    "https://www.reddit.com/r/{sub}/search.rss?{qs}",
    "https://old.reddit.com/r/{sub}/search.rss?{qs}",
)
_UA = "tradingagents/0.2 (+https://github.com/TauricResearch/TradingAgents)"
_ATOM_NS = "{http://www.w3.org/2005/Atom}"


@dataclass(frozen=True)
class _RssPost:
    title: str
    created_label: str
    permalink: str
    excerpt: str


def _looks_like_empty_json_result(block: str) -> bool:
    return "<no Reddit posts found mentioning" in block


def _read_text(req: Request, timeout: float) -> str:
    with urlopen(req, timeout=timeout) as resp:
        payload = resp.read()
    return payload.decode("utf-8", errors="replace")


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    without_tags = re.sub(r"<[^>]+>", " ", value)
    normalized = re.sub(r"\s+", " ", html.unescape(without_tags))
    return normalized.strip()


def _parse_atom_feed(payload: str, limit: int) -> list[_RssPost]:
    root = ElementTree.fromstring(payload)
    posts = []
    for entry in root.findall(f"{_ATOM_NS}entry")[:limit]:
        title = _clean_text(entry.findtext(f"{_ATOM_NS}title"))
        updated = _clean_text(entry.findtext(f"{_ATOM_NS}updated"))
        excerpt = _clean_text(
            entry.findtext(f"{_ATOM_NS}content")
            or entry.findtext(f"{_ATOM_NS}summary")
        )
        permalink = ""
        for link_el in entry.findall(f"{_ATOM_NS}link"):
            href = link_el.attrib.get("href")
            if href:
                permalink = href
                break
        if title:
            posts.append(
                _RssPost(
                    title=title,
                    created_label=updated[:10] if updated else "?",
                    permalink=permalink,
                    excerpt=excerpt,
                )
            )
    return posts


def _parse_rss_feed(payload: str, limit: int) -> list[_RssPost]:
    root = ElementTree.fromstring(payload)
    posts = []
    for item in root.findall("./channel/item")[:limit]:
        title = _clean_text(item.findtext("title"))
        published = _clean_text(item.findtext("pubDate"))
        excerpt = _clean_text(item.findtext("description"))
        if title:
            posts.append(
                _RssPost(
                    title=title,
                    created_label=published[:16] if published else "?",
                    permalink=_clean_text(item.findtext("link")),
                    excerpt=excerpt,
                )
            )
    return posts


def _parse_reddit_rss(payload: str, limit: int) -> list[_RssPost]:
    try:
        posts = _parse_atom_feed(payload, limit)
    except ElementTree.ParseError:
        return _parse_rss_feed(payload, limit)
    return posts or _parse_rss_feed(payload, limit)


def _fetch_subreddit_rss(
    ticker: str,
    sub: str,
    limit: int,
    timeout: float,
) -> list[_RssPost]:
    qs = urlencode({
        "q": ticker,
        "restrict_sr": "on",
        "sort": "new",
        "t": "week",
        "limit": limit,
    })
    headers = {
        "User-Agent": _UA,
        "Accept": "application/atom+xml, application/rss+xml, text/xml, */*",
    }

    for api in _RSS_APIS:
        url = api.format(sub=sub, qs=qs)
        req = Request(url, headers=headers)
        try:
            return _parse_reddit_rss(_read_text(req, timeout), limit)
        except (HTTPError, URLError, ElementTree.ParseError, TimeoutError) as exc:
            logger.warning(
                "Reddit RSS fetch failed for r/%s · %s: %s",
                sub,
                ticker,
                exc,
            )
    return []


def fetch_reddit_rss_posts(
    ticker: str,
    subreddits: Iterable[str] = DEFAULT_SUBREDDITS,
    limit_per_sub: int = 5,
    timeout: float = 10.0,
    inter_request_delay: float = 0.4,
) -> str:
    """Fetch Reddit search RSS posts and format them for prompt injection."""
    subreddits = tuple(subreddits)
    blocks = []
    total_posts = 0

    for i, sub in enumerate(subreddits):
        if i > 0:
            time.sleep(inter_request_delay)
        posts = _fetch_subreddit_rss(ticker, sub, limit_per_sub, timeout)
        total_posts += len(posts)
        if not posts:
            blocks.append(
                f"r/{sub}: <no RSS posts found mentioning {ticker.upper()} "
                "in the past 7 days>"
            )
            continue

        lines = [
            f"r/{sub} — {len(posts)} recent posts mentioning {ticker.upper()} "
            "(via Reddit RSS; engagement unavailable):"
        ]
        for post in posts:
            excerpt = post.excerpt[:240] + "..."
            if len(post.excerpt) <= 240:
                excerpt = post.excerpt
            lines.append(
                f"  [{post.created_label} · engagement n/a] {post.title}"
                + (f"\n    link: {post.permalink}" if post.permalink else "")
                + (f"\n    body excerpt: {excerpt}" if excerpt else "")
            )
        blocks.append("\n".join(lines))

    if total_posts == 0:
        return (
            f"<no Reddit RSS posts found mentioning {ticker.upper()} across "
            f"{', '.join(f'r/{s}' for s in subreddits)} in the past 7 days>"
        )
    return "\n\n".join(blocks)


def fetch_reddit_posts(
    ticker: str,
    subreddits: Iterable[str] = DEFAULT_SUBREDDITS,
    limit_per_sub: int = 5,
    timeout: float = 10.0,
    inter_request_delay: float = 0.4,
) -> str:
    """Use the existing Reddit JSON fetcher, then fall back to RSS if empty."""
    subreddits = tuple(subreddits)
    json_block = fetch_json_reddit_posts(
        ticker,
        subreddits=subreddits,
        limit_per_sub=limit_per_sub,
        timeout=timeout,
        inter_request_delay=inter_request_delay,
    )
    if not _looks_like_empty_json_result(json_block):
        return json_block

    rss_block = fetch_reddit_rss_posts(
        ticker,
        subreddits=subreddits,
        limit_per_sub=limit_per_sub,
        timeout=timeout,
        inter_request_delay=inter_request_delay,
    )
    if "<no Reddit RSS posts found mentioning" in rss_block:
        return json_block
    return rss_block
