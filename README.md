<div align="center">

# MangaFlow

**Self-Hosted Personal Manga, Manhwa & Manhua Library Tracker**

[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](#quick-start)
[![Multi-Arch](https://img.shields.io/badge/Arch-amd64%20%7C%20arm64-orange)](#quick-start)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](./Dockerfile)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)](./app/main.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)
[![Ko-fi](https://img.shields.io/badge/Support%20on-Ko--fi-FF5E5B?logo=ko-fi&logoColor=white)](https://ko-fi.com/umbranoctis)

A clean, fast, self-hosted app for your home NAS or server that keeps track of every manga, manhwa, and manhua you read across the web. No subscriptions, no cloud accounts, and no API keys required.

<br>

![MangaFlow Library Dashboard](./docs/screenshots/01-library-dashboard.jpg)

</div>

---

## What Is MangaFlow?

If you read manga, manhwa, or manhua across multiple websites, it is easy to lose track of what chapter you were on or forget when new chapters drop. **MangaFlow** runs privately on your own NAS or computer (Synology, Ugreen, Unraid, TrueNAS, Raspberry Pi, or any Docker host) and puts your entire reading list in one visual, easy-to-use library.

- **Your Visual Library Dashboard (Shown Above):** Filter by status (*Reading*, *Plan to Read*, *Completed*, *On Hiatus*) or custom genre tags, star your favorites, or click **Random** when you cannot decide what to read next.
- **One-Click Chapter Sync:** Hit **Sync Chapters** whenever you want MangaFlow to check your tracked series for new chapters and highlight them with a bright **NEW** button.
- **Automatic Local Cover Art:** Hit **Fetch Covers** to find missing cover art and save every cover directly on your NAS so images always load fast and never break.
- **100% Private & Free:** No subscriptions, no cloud databases, and no API keys required.

---

## Feature Tour

### 1. Discover New Manga

Looking for something new to read? The **Discover** page recommends manga and manhwa tailored to your Favorites and most-read series (with no API key needed).

- Click **Refresh Recommendations** anytime for a fresh batch of ideas.
- Click **+ Plan to Read** and MangaFlow automatically checks the reading sites you already use to see if Chapter 1 is available there, so you can start reading right away.

<p align="center">
  <img src="./docs/screenshots/07-discover-manga.jpg" alt="Discover New Manga" width="820">
</p>

---

### 2. 7-Day Weekly Release Calendar

See your whole week of manga releases at a glance in a clean Monday-through-Sunday calendar.

- **Auto-Learning:** As you click *Sync Chapters* over time, MangaFlow learns which day of the week each series normally releases and places it on the calendar automatically.
- **Instant Pinning:** Already know your favorite manhwa drops every Friday? Pin it to Friday right away with one click.
- **Hiatus Alerts:** Automatically flags series that have gone quiet much longer than usual.

<p align="center">
  <img src="./docs/screenshots/06-weekly-calendar.jpg" alt="7-Day Weekly Release Calendar" width="900">
</p>

---

### 3. Reading Stats Dashboard

Track your reading journey with fun, detailed statistics: total series collected, total chapters read, estimated hours and days spent reading, your most frequently read titles, which days of the week you read the most, and your top manga sites.

<p align="center">
  <img src="./docs/screenshots/05-reading-stats.png" alt="Reading Stats Dashboard" width="680">
</p>

---

### 4. Easy Adding, Importing & Exporting

Adding your existing collection takes seconds:

- **Single Add:** Paste any chapter link, set your chapter number, and you are done.
- **Import Bookmarks or CSV:** Already have dozens of manga saved in Chrome, Firefox, or Edge bookmarks? Export your bookmarks HTML file and import them all at once (duplicates are automatically skipped).
- **One-Click Bookmarklet:** Drag the **Send to MangaFlow** button to your browser's bookmarks bar to add any manga page you are reading with a single click.
- **CSV Export:** Export your full library anytime with all your chapters, tags, and favorites intact.

<p align="center">
  <img src="./docs/screenshots/03-add-manga-modal.png" alt="Add Manga, Import and Export" width="520">
</p>

---

### 5. Optional Auto-Tracking Browser Extension

Don't want to update your chapter numbers manually? Download your own pre-configured browser extension directly from inside MangaFlow (works on Chrome, Edge, Brave, and Firefox).

- As you read chapters in your browser, it quietly updates your progress in MangaFlow automatically.
- Completely optional and turned off by default, so you can toggle it on or off anytime.

<p align="center">
  <img src="./docs/screenshots/04-browser-extension.png" alt="Optional Browser Extension" width="520">
</p>

---

### 6. Admin Panel, Family Controls & One-Click Backups

The first account you create automatically becomes the **Admin**. From the Admin Panel you can:

- **Manage Accounts:** Open or close public signups, add accounts for family or friends, and reset passwords.
- **Parental & Guest Controls:** Click **Inspect & Controls** on any user to view their library, block specific titles or websites, limit daily chapter syncs, or set allowed reading days and hours.
- **One-Click Backup & Restore:** Download your entire database and all cached cover art as a single `.zip` file, and restore it just as easily if you ever move to a new NAS.

<p align="center">
  <img src="./docs/screenshots/02-admin-panel.png" alt="Admin Panel and Backup Restore" width="620">
</p>

---

## More Helpful Tools Included

- **Engine Health & Bulk Domain Swap (`/health`):** See which manga sites support automatic chapter checking. If a manga site changes its domain name, use **Bulk Domain Swap** to update all your series from the old domain to the new one in a single click.
- **Installable Mobile App (PWA):** Open MangaFlow on your phone and tap **"Add to Home Screen"** (Android or iOS) to use it like a full-screen mobile app.
- **Dark & Light Themes:** Switch between dark mode and light mode anytime from the top bar.

---

## Quick Start

### Option 1: Docker Compose (Recommended)

Save the following as `docker-compose.yml` (or paste into **Portainer -> Stacks -> Add Stack -> Web editor**):

```yaml
services:
  mangaflow:
    image: ghcr.io/gokuss7/mangaflow:latest
    container_name: mangaflow
    restart: unless-stopped
    ports:
      - "8420:8000"
    volumes:
      - mangaflow_data:/app/data
    environment:
      - TZ=UTC
      - ALLOW_REGISTRATION=true
      - COOKIE_SECURE=false

volumes:
  mangaflow_data:
```

Start the container:

```bash
docker compose up -d
```

Open **`http://<your-server-ip>:8420`** in your browser and create your first account. The very first account registered automatically becomes the **Admin** account.

---

### Option 2: Build From Source (Git Repository / Portainer Stack)

```bash
git clone https://github.com/Gokuss7/MangaFlow.git
cd MangaFlow
docker compose up -d --build
```

In **Portainer**, you can also deploy directly via **Stacks -> Add Stack -> Repository**, pointing to this Git repository with Compose path `docker-compose.yml`.

---

### Option 3: Single `docker run` Command

```bash
docker run -d \
  --name mangaflow \
  --restart unless-stopped \
  -p 8420:8000 \
  -v mangaflow_data:/app/data \
  -e TZ=UTC \
  -e ALLOW_REGISTRATION=true \
  ghcr.io/gokuss7/mangaflow:latest
```

---

## NAS Volume Tips (Synology, Ugreen, Unraid, TrueNAS)

The default `mangaflow_data:/app/data` named volume works everywhere with zero setup. If you prefer storing your SQLite database and cached covers in a visible shared folder on your NAS, swap the volume line to a host path:

```yaml
volumes:
  - /path/to/your/docker/mangaflow/data:/app/data
```

Inside `/app/data`, MangaFlow automatically creates:
- `mangaflow.db` (SQLite database in WAL mode)
- `.secret_key` (persistent session signing key)
- `covers/` (locally cached manga cover images)

---

## Environment Variables

| Variable | Default | Description |
| :--- | :--- | :--- |
| `TZ` | `UTC` | Your local timezone (e.g. `America/New_York`, `Europe/Berlin`). Used for reading schedules and timestamps. |
| `DATA_DIR` | `/app/data` | Persistent directory inside the container where `mangaflow.db`, `.secret_key`, and `covers/` are stored. |
| `ALLOW_REGISTRATION` | `true` | Initial signup setting. Can also be toggled live anytime from the Admin Panel (`/admin`). |
| `COOKIE_SECURE` | `false` | Set to `true` only if you serve MangaFlow exclusively over HTTPS (behind Nginx Proxy Manager, Caddy, Traefik, Cloudflare Tunnel, or Tailscale Funnel). |
| `SECRET_KEY` | *(auto)* | Optional fixed session signing key. If omitted, a secure random key is auto-generated in `/app/data/.secret_key`. |
| `HTTP_PROXY` / `HTTPS_PROXY` | *(empty)* | Optional proxy URL for chapter sync requests (can also be configured live in `/admin`). |

---

## First-Time Setup Guide

1. **Create Admin Account:** Visit `http://<your-server-ip>:8420` and register your account.
2. **Import Your Manga:** Click **+ Add Manga -> Import** to upload Chrome/Firefox/Edge HTML Bookmarks or a CSV file.
3. **Enable Chapter Sync:** Click **Manage -> Select All -> 🔔 Track** (or click the bell icon on individual cards), then hit **Sync Chapters**.
4. **Cache Covers Locally:** Click **Fetch Covers** to find missing covers and cache all cover images directly on your NAS.
5. **Lock Down Signups (Optional):** Open **Admin (`/admin`)** and toggle **Registrations: CLOSED** once all family/personal accounts are created.

---

## Backup & Restore

- **One-Click Full Backup:** Open **Admin (`/admin`) -> Download Backup (.zip)**. This uses SQLite's safe online backup API to package `mangaflow.db` and all cached covers in `covers/` into a single `.zip` file.
- **One-Click Restore:** Upload any `.zip` or `.db` backup in **Admin (`/admin`) -> Restore Backup**.
- **Per-User CSV Backup:** Any user can export or import their own library via **+ Add Manga -> Export / Import**.

---

## Reverse Proxy & HTTPS

If you expose MangaFlow behind a reverse proxy (Nginx Proxy Manager, Caddy, Traefik, Cloudflare Tunnel, or Tailscale Funnel):
1. Proxy traffic to container port `8000` (or host port `8420`).
2. Set `COOKIE_SECURE=true` in your environment variables.
3. Close public registration in `/admin` and consider setting a **Daily Sync Limit** on guest accounts.
4. Built-in rate limiting automatically protects `/api/auth/login` and `/api/auth/register` (15 attempts per minute per IP).

---

## Architecture Overview

```text
MangaFlow Container (python:3.12-slim)
├── FastAPI + Uvicorn (Web UI + REST API + Background Job Runner)
├── SQLite WAL Database (/app/data/mangaflow.db)
├── Local Cover Cache (/app/data/covers/)
├── Chapter Sync Engine (Predictive URL + 16KB Streaming Soft-404 Validator)
├── Cover Enricher (Jikan / MyAnimeList + MangaDex Public APIs)
└── Discover Engine (AniList GraphQL Public API)
```

---

## Disclaimer

MangaFlow is a self-hosted personal bookmark and reading-progress tracker. It does not host, mirror, scrape full chapters, or distribute any copyrighted manga content. Users supply their own reading URLs.

## Support MangaFlow

MangaFlow is 100% free and open-source with zero subscriptions or paywalls. If it makes tracking your reading list easier and you would like to support ongoing updates, you can [buy me a coffee on Ko-fi](https://ko-fi.com/umbranoctis). Every tip is greatly appreciated!

## License

Released under the [MIT License](./LICENSE).
