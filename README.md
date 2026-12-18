# discord-mc-index

A JSON index of the Minecraft Bedrock mods posted in the QYCottage Discord `#plugins` forum
(guild `1124235469245382698`, forum `1429386988930203729`), built for the LeviLauncher fork
`com.kai.mclauncher` so its Package Manager can list the forum's mods next to the LeviMC
catalogue.

## `discord-mc.json`

| Field | Meaning |
|---|---|
| `schema` | Index format, currently `1` |
| `generated` | When the index was built, UTC |
| `guild`, `forum` | Where the posts came from |
| `tags` | Every forum tag seen (`Android (.so)`, `Windows (.dll)`) |
| `mods[]` | One entry per forum post, newest first |

Each `mods[]` entry has `id`, `name`, `author`, `created`, `tags`, `summary`, `description`,
`images`, `videos`, `repos`, `discord_url`, and `downloads[]`. A download is
`{name, url, size, platform, version, kind}` where `platform` is `android-arm64`,
`win-x64` or `unknown`, and `kind` is the file extension (`levipack`, `zip`, `mcmod`, `so`,
`dll`) or `page` for a link to a host page (QyCottage, MediaFire, ...).

Discord CDN links are signed and expire after about a day, which is why this file is rebuilt
on a schedule.

## Refreshing

`build_index.py` needs a Discord user token in the `DISCORD_TOKEN` environment variable, or a
token file passed with `--token-file`. It talks to the Discord API directly (no bot), walks
the forum threads, and enriches posts that only link a GitHub repository with that
repository's latest release assets.

```
DISCORD_TOKEN=... python build_index.py --out discord-mc.json
```

The scheduled workflow in `.github/workflows/refresh.yml` runs it once a day and commits the
result. Nothing else is stored here: no tokens, no user data beyond the posts' public text.
