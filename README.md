<div align="center">

# MangaFlow

**Self-Hosted Personal Manga, Manhwa & Manhua Library Tracker**

[![Docker](https://img.shields.io/badge/Docker-Ready-2496ED?logo=docker&logoColor=white)](#quick-start)
[![Multi-Arch](https://img.shields.io/badge/Arch-amd64%20%7C%20arm64-orange)](#quick-start)
[![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](./Dockerfile)
[![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)](./app/main.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](./LICENSE)

A fast, lightweight, all-in-one Docker application to track your reading progress across any manga site on the web. Zero cloud databases, zero API keys, zero subscriptions.

<br>

![MangaFlow Library Dashboard](./docs/screenshots/01-library-dashboard.jpg)

</div>

---

## Screenshots

<table>
  <tr>
    <td align="center" width="50%">
      <strong>Discover New Manga</strong><br>
      <img src="./docs/screenshots/07-discover-manga.jpg" alt="Discover New Manga" width="100%">
    </td>
    <td align="center" width="50%">
      <strong>7-Day Weekly Release Calendar</strong><br>
      <img src="./docs/screenshots/06-weekly-calendar.jpg" alt="Weekly Release Calendar" width="100%">
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <strong>Reading Stats Dashboard</strong><br>
      <img src="./docs/screenshots/05-reading-stats.png" alt="Reading Stats" width="100%">
    </td>
    <td align="center" width="50%">
      <strong>Admin Panel &amp; Backup / Restore</strong><br>
      <img src="./docs/screenshots/02-admin-panel.png" alt="Admin Panel" width="100%">
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <strong>Add Manga, Import &amp; Export</strong><br>
      <img src="./docs/screenshots/03-add-manga-modal.png" alt="Add Manga Modal" width="100%">
    </td>
    <td align="center" width="50%">
      <strong>Optional Zero-Click Browser Extension</strong><br>
      <img src="./docs/screenshots/04-browser-extension.png" alt="Browser Extension" width="100%">
    </td>
  </tr>
</table>

---

## Why MangaFlow?

- **Single Container, Zero External Dependencies:** Powered by Python (FastAPI) and a local SQLite database that auto-creates itself on first startup. Runs effortlessly on Synology, Ugreen, Unraid, TrueNAS, Raspberry Pi, or any Docker host.
- **Keep Everything Local:** Cover art is automatically downloaded and cached on your own NAS (`/app/data/covers/`), so your library loads instantly and never suffers from broken external image links.
- **Built for Personal & Family Use:** Multi-user accounts with separate libraries, an Admin Panel with parental controls, and one-click full ZIP backup & restore.

---

## Key Features

| Feature | Description |
| :--- | :--- |
| **Unified Library UI** | Dark & light themes, instant search, status filters, favorites, custom genre/theme tags, Bulk Manage with **Select All**, and a **🎲 Random** picker. |
| **On-Demand Chapter Sync** | Click **Sync Chapters** to check your auto-tracked series for new releases with 16KB streaming soft-404 validation, 301 slug-rename auto-healing, zero-padding/format-drift handling, and polite per-domain rate limiting. |
| **Local Cover Caching** | Click **Fetch Covers** to automatically pull missing covers from free public Jikan (MyAnimeList) and MangaDex APIs and cache them locally on disk. |
| **Discover Recommendations** | Dedicated `/discover` page powered by AniList's free public GraphQL API (no API key required). Clicking **+ Plan to Read** automatically probes your healthy providers for Chapter 1! |
| **7-Day Weekly Calendar** | Dedicated `/calendar` page with a Monday through Sunday visual grid. Pin release days manually or let Sync Chapters auto-learn each series' release cadence and flag silent hiatuses. |
| **Reading Stats Dashboard** | Dedicated `/stats` page showing total series, chapters read, estimated hours/days read, most frequently read titles, day-of-week activity chart, top tags, and provider breakdown. |
| **Engine Health & Bulk Domain Swap** | Dedicated `/health` dashboard showing provider status (Automated, Manual, Unsupported) plus a **Bulk Domain Swap** tool to migrate dozens of series to a new mirror domain in one click. |
| **Import & Export** | Import directly from Chrome/Firefox/Edge HTML Bookmarks or CSV (with automatic duplicate skipping), and export full CSV backups preserving tags, favorites, and sync flags. |
| **Dynamic Bookmarklet & Browser Extension** | Drag-and-drop **Send to MangaFlow** bookmarklet plus an optional, pre-configured Chrome/Edge/Brave/Firefox **Zero-Click Auto-Tracking Extension** (off by default, can be toggled anytime). |
| **Admin Panel & Parental Controls** | First registered account becomes Admin (`/admin`): manage users, toggle public signups, download/restore full `.zip` backups, inspect user stats, restrict specific titles or domains, set daily sync limits, and enforce allowed reading days/hours. |
| **Installable Mobile PWA** | Supports "Add to Home Screen" on Android and iOS for a full-screen app experience. |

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

## License

Released under the [MIT License](./LICENSE).
