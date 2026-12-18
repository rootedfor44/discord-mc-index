"""Builds discord-mc.json from the QYCottage "plugins" forum.

Every thread in the forum becomes one entry. Its starter message is read for text, images,
videos, Discord attachments, GitHub releases and host links (QyCottage, MediaFire, ...), and
each entry keeps its forum tags ("Android (.so)", "Windows (.dll)").

The token is a user token and must never be committed. Pass it with --token-file (default:
%C:\\Users\\<you>\\android-lab\\work\\discordmc\\token.txt) or DISCORD_TOKEN in the environment.

Usage:
    python build_index.py                     # writes discord-mc.json next to this script
    python build_index.py --out some.json
    python build_index.py --publish DIR       # also copy into a clone of the index repo and push
"""

import argparse
import datetime
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_TOKEN = r"C:\Users\HP\android-lab\work\discordmc\token.txt"
GH_CACHE = os.path.join(HERE, "github_cache.json")

GUILD = "1124235469245382698"        # QYCottage
FORUM = "1429386988930203729"        # #plugins
GITHUB_CACHE_HOURS = 6
SLEEP = 0.45

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "discord/1.0.9240 Chrome/128.0.6613.186 Electron/32.2.7 Safari/537.36")

HEADERS = {"Authorization": "", "User-Agent": UA, "Accept": "application/json"}

MOD_EXTS = (".mcmod", ".levipack", ".zip", ".so", ".dll")
GH_RE = re.compile(r"github\.com/([A-Za-z0-9_.\-]+)/([A-Za-z0-9_.\-]+)")
MD_HEADING = re.compile(r"^#{1,6}\s*", re.M)
MD_LINK = re.compile(r"\[([^\]]{1,80})\]\((https?://[^)\s]+)\)")
BARE_URL = re.compile(r"(?<![\(\[])(https?://[^\s<>\)\]]+)")
FILE_HOSTS = ("qycottage", "mediafire", "drive.google", "mega.nz", "mega.io", "workupload",
              "pixeldrain", "gofile", "dropbox", "1drv.ms", "onedrive", "sourceforge",
              "curseforge", "modrinth", "gitlab", "codeberg", "bitbucket")

# Forum tag names as QYCottage spells them -> the platform the app filters on.
TAG_PLATFORMS = {
    "android (.so)": "android-arm64",
    "windows (.dll)": "win-x64",
}


def log(*args):
    print(*args, flush=True)


def gh_token():
    try:
        out = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
        token = (out.stdout or "").strip()
        if out.returncode == 0 and token:
            return token
    except Exception:
        pass
    return None


def api_get(path, tries=4, auth=True):
    url = "https://discord.com/api/v9" + path
    for attempt in range(tries):
        req = urllib.request.Request(url, headers=HEADERS)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                time.sleep(SLEEP)
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            if exc.code == 429:
                try:
                    wait = float(json.loads(body).get("retry_after", 2))
                except Exception:
                    wait = 2.0
                log("   rate limited, waiting %.1fs" % wait)
                time.sleep(wait + 0.5)
                continue
            if exc.code == 401 and auth:
                log("   token rejected (401): %s" % body[:120])
                return None
            log("   HTTP", exc.code, path, body[:160])
            if attempt == tries - 1:
                return None
            time.sleep(1.5)
    return None


def http_get_json(url, headers, tries=3):
    for attempt in range(tries):
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=40) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (403, 404):
                return None
            log("   GitHub HTTP", exc.code, url)
            time.sleep(2)
        except Exception as exc:
            log("   GitHub error", exc)
            time.sleep(2)
    return None


def platform_of(name):
    low = name.lower()
    if low.endswith(".so") or any(k in low for k in ("android", "arm64", "aarch64")):
        return "android-arm64"
    if low.endswith(".dll") or any(k in low for k in ("windows", "win-x64", "win64", "win32", "x86_64")) \
            or low.endswith("-win.zip"):
        return "win-x64"
    return "unknown"


def version_of(name):
    m = re.search(r"(\d+\.\d+(?:\.\d+)?)", name)
    return m.group(1) if m else None


def platform_of_tags(tags):
    for tag in tags:
        platform = TAG_PLATFORMS.get(tag.strip().lower())
        if platform:
            return platform
    return "unknown"


def tag_names():
    channels = api_get("/guilds/%s/channels" % GUILD) or []
    for channel in channels:
        if str(channel.get("id")) == FORUM:
            return {t["id"]: t["name"] for t in (channel.get("available_tags") or [])}
    return {}


def collect_threads():
    threads = {}
    offset = 0
    while offset < 2000:
        res = api_get("/channels/%s/threads/search?sort_by=last_message_time&sort_order=desc&limit=25&offset=%d"
                      % (FORUM, offset))
        if not res:
            break
        batch = res.get("threads") or []
        for thread in batch:
            threads[thread["id"]] = thread
        if not res.get("has_more") or not batch:
            break
        offset += len(batch)
    before = None
    for _ in range(40):
        path = "/channels/%s/threads/archived/public?limit=100" % FORUM
        if before:
            path += "&before=" + urllib.parse.quote(before)
        res = api_get(path)
        if not res:
            break
        batch = res.get("threads") or []
        for thread in batch:
            threads.setdefault(thread["id"], thread)
        if not res.get("has_more") or not batch:
            break
        before = (batch[-1].get("thread_metadata") or {}).get("archive_timestamp")
        if not before:
            break
    return list(threads.values())


def starter_message(thread_id):
    messages = api_get("/channels/%s/messages?limit=1&after=0" % thread_id)
    if not messages:
        return None
    return messages[0]


def summary_of(content):
    text = MD_HEADING.sub("", content or "")
    text = re.sub(r"[*_`>|]+", "", text)
    for line in text.splitlines():
        line = line.strip()
        if len(line) >= 20:
            return line[:220]
    return (text.strip()[:220] or "")


def load_cache():
    try:
        with open(GH_CACHE, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def save_cache(cache):
    with open(GH_CACHE, "w", encoding="utf-8") as fh:
        json.dump(cache, fh, indent=1)


def release_of(repo, cache, token):
    """Latest release asset for a repo, cached."""
    now = time.time()
    cached = cache.get(repo)
    if cached and now - cached.get("at", 0) < GITHUB_CACHE_HOURS * 3600:
        return cached.get("downloads") or []

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "discord-mc-index"}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = http_get_json("https://api.github.com/repos/%s/releases/latest" % repo, headers)
    downloads = []
    if data:
        assets = data.get("assets") or []
        candidates = [a for a in assets if (a.get("name") or "").lower().endswith(MOD_EXTS)]
        if not candidates:
            candidates = [a for a in assets if (a.get("name") or "").lower().endswith((".tar.gz",))]
        for asset in candidates:
            name = asset.get("name") or ""
            downloads.append({
                "name": name,
                "url": asset.get("browser_download_url"),
                "size": asset.get("size"),
                "platform": platform_of(name),
                "version": version_of(name),
                "kind": os.path.splitext(name)[1].lstrip(".").lower(),
            })
        downloads.sort(key=lambda d: (d["platform"] == "unknown", d["kind"] not in ("mcmod", "zip")))
        page = data.get("html_url")
        if not downloads:
            downloads.append({"name": "Releases", "url": page, "size": 0,
                              "platform": "unknown", "version": None, "kind": "page"})
    cache[repo] = {"at": now, "downloads": downloads}
    return downloads


def build(out_file, token_file):
    token = os.environ.get("DISCORD_TOKEN") or open(token_file, encoding="utf-8").read().strip()
    HEADERS["Authorization"] = token
    gh = gh_token()
    tags = tag_names()
    threads = collect_threads()
    log("threads: %d" % len(threads))

    cache = load_cache()
    mods = []
    for index, thread in enumerate(threads, 1):
        message = starter_message(thread["id"])
        if not message:
            continue
        content = message.get("content") or ""
        images, videos, files, links = [], [], [], []
        for attachment in message.get("attachments", []):
            name = attachment.get("filename") or ""
            kind = os.path.splitext(name)[1].lstrip(".").lower()
            if kind in ("png", "jpg", "jpeg", "webp", "gif"):
                images.append(attachment.get("url"))
            elif kind in ("mp4", "webm", "mov"):
                videos.append(attachment.get("url"))
            elif ("." + kind) in MOD_EXTS:
                files.append({
                    "name": name,
                    "url": attachment.get("url"),
                    "size": attachment.get("size"),
                    "platform": platform_of(name),
                    "version": version_of(name),
                    "kind": kind,
                })
        for embed in message.get("embeds", []):
            url = embed.get("url") or ""
            kind = (embed.get("type") or "").lower()
            if "youtube" in url or "youtu.be" in url or "streamable" in url or "bilibili" in url or kind in ("video", "gifv"):
                videos.append(url)
            if embed.get("image", {}).get("url"):
                images.append(embed["image"]["url"])
            if embed.get("thumbnail", {}).get("url"):
                images.append(embed["thumbnail"]["url"])
        for match in GH_RE.finditer(content):
            owner, name = match.group(1), match.group(2)
            if name.endswith(".git"):
                name = name[: -len(".git")]
            repo = "%s/%s" % (owner, name)
            if repo.lower() not in [l.lower() for l in links]:
                links.append(repo)

        # Every link the post offers, with the text the author gave it: "Download", "Releases", ...
        external = []
        for label, url in MD_LINK.findall(content):
            low = url.lower()
            if "github.com" in low or "discord.gg" in low or "discord.com" in low:
                continue
            external.append({"label": label.strip(), "url": url})
        for url in BARE_URL.findall(content):
            low = url.lower()
            if "github.com" in low or "discord.gg" in low or "discord.com" in low:
                continue
            if any(ex["url"] == url for ex in external):
                continue
            if any(host in low for host in FILE_HOSTS):
                external.append({"label": "Download", "url": url})

        downloads = list(files)
        if not downloads:
            for repo in links[:1]:
                downloads = release_of(repo, cache, gh)
        tags_of_mod = [tags.get(t, t) for t in (thread.get("applied_tags") or [])]
        tagged_platform = platform_of_tags(tags_of_mod)
        if downloads:
            for entry in downloads:
                if entry.get("platform") == "unknown" and tagged_platform != "unknown":
                    entry["platform"] = tagged_platform
        for entry in external:
            downloads.append({
                "name": entry["label"] or entry["url"],
                "url": entry["url"],
                "size": 0,
                "platform": "unknown" if tagged_platform == "unknown" else tagged_platform,
                "version": version_of(entry["url"]),
                "kind": "page",
            })

        mods.append({
            "id": thread["id"],
            "name": (thread.get("name") or "").strip(),
            "author": (message.get("author") or {}).get("global_name")
                      or (message.get("author") or {}).get("username"),
            "created": (thread.get("thread_metadata") or {}).get("create_timestamp"),
            "tags": tags_of_mod,
            "reactions": sum(r.get("count", 0) for r in message.get("reactions", [])),
            "comments": max(0, (thread.get("message_count") or 1) - 1),
            "summary": summary_of(content),
            "description": content[:4000],
            "images": images[:6],
            "videos": videos[:3],
            "repos": links[:3],
            "downloads": downloads,
            "discord_url": "https://discord.com/channels/%s/%s" % (GUILD, thread["id"]),
        })
        if index % 25 == 0:
            log("  built %d/%d" % (index, len(threads)))
        if index % 10 == 0:
            save_cache(cache)

    save_cache(cache)
    mods.sort(key=lambda m: m.get("created") or "", reverse=True)
    document = {
        "schema": 1,
        "generated": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": "QYCottage plugins",
        "forum": FORUM,
        "guild": GUILD,
        "tags": sorted({t for m in mods for t in m["tags"]}),
        "mods": mods,
    }
    with open(out_file, "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=1, ensure_ascii=False)

    with_download = sum(1 for m in mods if any(d.get("kind") not in ("page", None) for d in m["downloads"]))
    log("\nmods: %d, with a real download: %d, size: %.1f KB"
        % (len(mods), with_download, os.path.getsize(out_file) / 1024.0))
    log("written", out_file)
    return 0


def publish(out_file, repo_dir):
    if not os.path.isdir(os.path.join(repo_dir, ".git")):
        log("index repo not cloned yet:", repo_dir)
        return 1
    target = os.path.join(repo_dir, "discord-mc.json")
    with open(out_file, "rb") as src, open(target, "wb") as dst:
        dst.write(src.read())
    steps = [
        ["git", "add", "discord-mc.json"],
        ["git", "-c", "user.name=discord-mc-index", "-c", "user.email=index@localhost",
         "commit", "-m", "index %s" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M")],
        ["git", "push"],
    ]
    for step in steps:
        result = subprocess.run(step, cwd=repo_dir, capture_output=True, text=True)
        if result.returncode != 0:
            log("failed:", " ".join(step))
            log((result.stdout or "") + (result.stderr or ""))
            return 1
    log("published to the index repo")
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(HERE, "discord-mc.json"))
    parser.add_argument("--token-file", default=DEFAULT_TOKEN)
    parser.add_argument("--publish", metavar="REPO_DIR", default=None)
    args = parser.parse_args()
    code = build(args.out, args.token_file)
    if code == 0 and args.publish:
        code = publish(args.out, args.publish)
    sys.exit(code)
