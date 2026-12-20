# PostgreSQL + TimescaleDB + PostGIS Setup Guide

Body Language uses PostgreSQL enhanced with **TimescaleDB** (Apache 2.0 / Community self-hosted license) for time-series hypertables and **PostGIS** for 3D polygon geofencing.

---

## 1. Installation

### Arch Linux
```bash
sudo pacman -Syu postgresql timescaledb postgis
```

Initialize the database cluster if not already initialized:
```bash
sudo -iu postgres initdb -D /var/lib/postgres/data
```

Enable `timescaledb` in `/var/lib/postgres/data/postgresql.conf`:
```ini
shared_preload_libraries = 'timescaledb'
```

Start PostgreSQL:
```bash
sudo systemctl enable --now postgresql
```

### Ubuntu
Follow the official Timescale APT repository setup, then install:
```bash
sudo apt install -y postgresql-17 timescaledb-2-postgresql-17 postgis postgresql-17-postgis-3
sudo timescaledb-tune --quiet --yes
sudo systemctl restart postgresql
```

---

## 2. Create User, Database & Apply Phase 1 Schema

```bash
sudo -iu postgres psql <<EOF
CREATE ROLE bluelabs WITH LOGIN PASSWORD 'change_me';
CREATE DATABASE body_language OWNER bluelabs;
\c body_language
CREATE EXTENSION IF NOT EXISTS timescaledb;
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS pgcrypto;
GRANT ALL ON SCHEMA public TO bluelabs;
EOF
```

Apply the initial DDL schema and `tunables` seed data:
```bash
psql -U bluelabs -h 127.0.0.1 -d body_language -f sql/001_initial_schema.sql
```
