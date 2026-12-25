# Oddyssey

Oddyssey is a faceless English-language YouTube channel about strange and astonishing discoveries in nature, science, space, and the human body.

## Content pipeline
- Daily short videos rotate through a curated list of wonder topics.
- Weekly explainers use source text retrieved from Wikipedia and rotate through the same subject area.
- Scripts are generated with factual constraints and checked against the supplied source text.
- Video scenes use free-licensed Wikimedia Commons photos when available, with procedural backgrounds as a fallback; no third-party video clips are copied.
- Paid image-generation APIs are not called by the default workflows.
- Uploads are private by default.

## Public publishing
The GitHub Actions workflows read the repository variable `PUBLISH_PUBLIC`.
Leave it unset or set it to `false` to upload private videos. Set it explicitly to `true` only when public publishing is intended.

## Required GitHub Actions secrets
- `OPENROUTER_API_KEY`
- `YT_CLIENT_ID`
- `YT_CLIENT_SECRET`
- `YT_REFRESH_TOKEN`

Never commit real API keys, OAuth tokens, or a `.env` file. Keep local secrets in environment variables or an ignored `.env` file.
