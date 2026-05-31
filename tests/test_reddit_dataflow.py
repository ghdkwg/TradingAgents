from urllib.error import HTTPError

from tradingagents.dataflows import reddit_rss


class _Response:
    def __init__(self, text):
        self._payload = text.encode()

    def read(self):
        return self._payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


def test_reddit_rss_wrapper_keeps_json_result(monkeypatch):
    def fake_json_fetch(*args, **kwargs):
        return (
            "r/stocks — 1 recent posts mentioning NVDA:\n"
            "  [2026-05-31 · 1↑ · 1c] JSON post"
        )

    monkeypatch.setattr(reddit_rss, "fetch_json_reddit_posts", fake_json_fetch)

    result = reddit_rss.fetch_reddit_posts(
        "NVDA",
        subreddits=("stocks",),
        inter_request_delay=0,
    )

    assert "JSON post" in result
    assert "via Reddit RSS" not in result


def test_reddit_rss_wrapper_falls_back_when_json_is_empty(monkeypatch):
    def fake_json_fetch(*args, **kwargs):
        return "<no Reddit posts found mentioning NVDA across r/stocks in the past 7 days>"

    calls = []

    def fake_urlopen(req, timeout):
        calls.append(req.full_url)
        return _Response("""<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom">
  <entry>
    <title>NVDA earnings thread</title>
    <updated>2026-05-31T10:00:00+00:00</updated>
    <link href="https://www.reddit.com/r/stocks/comments/abc/nvda/" />
    <content type="html">&lt;p&gt;Revenue discussion&lt;/p&gt;</content>
  </entry>
</feed>""")

    monkeypatch.setattr(reddit_rss, "fetch_json_reddit_posts", fake_json_fetch)
    monkeypatch.setattr(reddit_rss, "urlopen", fake_urlopen)

    result = reddit_rss.fetch_reddit_posts(
        "NVDA",
        subreddits=("stocks",),
        inter_request_delay=0,
    )

    assert "via Reddit RSS; engagement unavailable" in result
    assert "NVDA earnings thread" in result
    assert "link: https://www.reddit.com/r/stocks/comments/abc/nvda/" in result
    assert "body excerpt: Revenue discussion" in result
    assert calls == [(
        "https://www.reddit.com/r/stocks/search.rss?"
        "q=NVDA&restrict_sr=on&sort=new&t=week&limit=5"
    )]


def test_reddit_rss_wrapper_returns_json_empty_when_rss_empty(monkeypatch):
    json_empty = (
        "<no Reddit posts found mentioning NVDA across r/stocks in the past 7 days>"
    )

    def fake_json_fetch(*args, **kwargs):
        return json_empty

    def blocked_urlopen(req, timeout):
        raise HTTPError(
            url=req.full_url,
            code=403,
            msg="Forbidden",
            hdrs={},
            fp=None,
        )

    monkeypatch.setattr(reddit_rss, "fetch_json_reddit_posts", fake_json_fetch)
    monkeypatch.setattr(reddit_rss, "urlopen", blocked_urlopen)

    result = reddit_rss.fetch_reddit_posts(
        "NVDA",
        subreddits=("stocks",),
        inter_request_delay=0,
    )

    assert result == json_empty


def test_reddit_rss_parser_accepts_rss_channel_format():
    posts = reddit_rss._parse_reddit_rss(
        """<?xml version="1.0" encoding="UTF-8"?>
<rss><channel>
  <item>
    <title>MSFT discussion</title>
    <pubDate>Sun, 31 May 2026 10:00:00 GMT</pubDate>
    <link>https://www.reddit.com/r/investing/comments/xyz/msft/</link>
    <description>&lt;p&gt;Cloud and AI debate&lt;/p&gt;</description>
  </item>
</channel></rss>""",
        5,
    )

    assert posts[0].title == "MSFT discussion"
    assert posts[0].excerpt == "Cloud and AI debate"
