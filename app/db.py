"""Shared MySQL connection helper for the ShelfShare loader and GUI."""
import configparser
import os
import ssl
import urllib.request

import mysql.connector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config.ini")


def load_config():
    cfg = configparser.ConfigParser()
    cfg.read(CONFIG_PATH)
    sec = cfg["mysql"] if cfg.has_section("mysql") else {}
    return {
        "host": os.environ.get("SHELFSHARE_DB_HOST", sec.get("host", "127.0.0.1")),
        "port": int(os.environ.get("SHELFSHARE_DB_PORT", sec.get("port", "3306"))),
        "user": os.environ.get("SHELFSHARE_DB_USER", sec.get("user", "root")),
        "password": os.environ.get("SHELFSHARE_DB_PASSWORD", sec.get("password", "")),
        "database": os.environ.get("SHELFSHARE_DB_NAME", sec.get("database", "shelfshare")),
    }


def connect(with_database=True, **overrides):
    params = load_config()
    params.update(overrides)
    if not with_database:
        params.pop("database", None)
    return mysql.connector.connect(charset="utf8mb4", use_unicode=True, **params)


def https_open(url, timeout=120, headers=None):
    """urlopen with the certifi CA bundle, so downloads also work with the python.org macOS
    build of Python (which ships without system certificates)."""
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "ShelfShare-course-project/1.0"})
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)
