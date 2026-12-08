"""Persistence: SQLite locally, TimescaleDB (PostgreSQL + hypertables) in production. SQLAlchemy Core, no ORM magic."""
import json
import logging
import time
from pathlib import Path

from sqlalchemy import (JSON, BigInteger, Column, Float, Integer, MetaData, String, Table, Text, create_engine, desc, insert,
                        select, text, update)

from .config import settings

log = logging.getLogger("causaltwin.db")
meta = MetaData()

risk = Table("risk", meta,  # epoch seconds (integer: TimescaleDB needs an integer or timestamp time column)  # epoch s: hypertable needs an integer time column
             Column("ts", Float, nullable=False, index=True), Column("twin", String(40), index=True),
             Column("scenario", String(40)), Column("t", Integer), Column("risk", Float), Column("anomaly", Float))
incidents = Table("incidents", meta,
                  Column("id", Integer, primary_key=True), Column("twin", String(40), index=True), Column("scenario", String(40)),
                  Column("ts", Float), Column("t_start", Integer), Column("t_end", Integer), Column("failures", Integer),
                  Column("peak_risk", Float), Column("root_cause", JSON), Column("status", String(20)),
                  Column("summary", Text), Column("external", JSON))
actions = Table("actions", meta,
                Column("id", Integer, primary_key=True), Column("twin", String(40), index=True), Column("scenario", String(40)),
                Column("ts", Float), Column("t", Integer), Column("changes", JSON), Column("source", String(20)),
                Column("p_pred", Float), Column("p_base", Float), Column("p_real", Float), Column("failures", Integer),
                Column("status", String(20)))
alerts = Table("alerts", meta,
               Column("id", Integer, primary_key=True), Column("ts", Float), Column("twin", String(40)),
               Column("scenario", String(40)), Column("risk", Float), Column("text", Text), Column("channels", JSON))

engine = None


def init():
    global engine
    url = settings.database_url
    if url.startswith("sqlite"):
        Path(url.split("///", 1)[1]).parent.mkdir(parents=True, exist_ok=True)
    try:
        engine = create_engine(url, pool_pre_ping=True, future=True)
        meta.create_all(engine)
        if engine.dialect.name == "postgresql":
            with engine.begin() as c:
                c.execute(text("CREATE EXTENSION IF NOT EXISTS timescaledb"))
                c.execute(text("SELECT create_hypertable('risk', by_range('ts', 86400), if_not_exists => TRUE, migrate_data => TRUE)"))
        log.info("database ready: %s", engine.dialect.name)
    except Exception as e:                       # the twin keeps working without persistence
        log.warning("database unavailable (%s); running in-memory only", e)
        engine = None
    return engine is not None


def kind():
    if engine is None:
        return "none"
    return "timescaledb" if engine.dialect.name == "postgresql" else engine.dialect.name


def _exec(stmt):
    if engine is None:
        return None
    try:
        with engine.begin() as c:
            return c.execute(stmt)
    except Exception as e:
        log.warning("db write failed: %s", e)
        return None


def add_risk(rows):
    if rows:
        _exec(insert(risk).values([{**r, "ts": int(r["ts"])} for r in rows]))


def add_incident(**kw):
    r = _exec(insert(incidents).values(ts=time.time(), **kw))
    return r.inserted_primary_key[0] if r is not None else None


def update_incident(iid, **kw):
    if iid:
        _exec(update(incidents).where(incidents.c.id == iid).values(**kw))


def add_action(**kw):
    r = _exec(insert(actions).values(ts=time.time(), **kw))
    return r.inserted_primary_key[0] if r is not None else None


def update_action(aid, **kw):
    if aid:
        _exec(update(actions).where(actions.c.id == aid).values(**kw))


def add_alert(**kw):
    _exec(insert(alerts).values(ts=time.time(), **kw))


def recent(table_name, twin=None, scenario=None, limit=50):
    if engine is None:
        return []
    t = {"incidents": incidents, "actions": actions, "alerts": alerts}[table_name]
    q = select(t).order_by(desc(t.c.ts)).limit(limit)
    if scenario:
        q = q.where(t.c.scenario == scenario)
    try:
        with engine.connect() as c:
            return [dict(r._mapping) for r in c.execute(q)]
    except Exception:
        return []


def to_json(obj):
    return json.loads(json.dumps(obj, default=float))
