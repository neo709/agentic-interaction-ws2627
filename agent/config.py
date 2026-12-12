"""Konfiguration aus der .env-Datei und den Umgebungsvariablen lesen."""

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
DEFAULT_MAX_STEPS = 10
CONDITIONS = ("preview", "direct")
TIME_FORMAT = "%Y-%m-%dT%H:%M"  # wie "now" in context.json, z. B. 2026-10-29T07:20


class ConfigError(Exception):
    """Eine Einstellung fehlt oder ist ungültig."""


@dataclass(frozen=True)
class Config:
    base_url: str        # OPENAI_BASE_URL – Endpunkt des Modells
    model: str           # MODEL
    api_key: str         # OPENAI_API_KEY
    data_base_url: str   # DATA_BASE_URL – Mock-Daten
    max_steps: int       # MAX_STEPS – höchstens so viele Modellaufrufe pro Lauf
    condition: str       # CONDITION – "preview" (erst fragen) oder "direct" (ausführen, dann berichten)
    auto_approve: bool   # AUTO_APPROVE=1 – in preview ohne Nachfrage freigeben
    guard: bool = True   # GUARD=off – Filter aus, nur um den Angriff vorzuführen (Übung 7)


def is_time(value) -> bool:
    try:
        return datetime.strptime(value, TIME_FORMAT).strftime(TIME_FORMAT) == value
    except (TypeError, ValueError):
        return False


def load_config() -> Config:
    # override=False: Schon gesetzte Umgebungsvariablen haben Vorrang vor .env.
    load_dotenv(ENV_FILE, override=False)

    names = ["OPENAI_BASE_URL", "MODEL", "OPENAI_API_KEY", "DATA_BASE_URL"]
    values = {name: os.environ.get(name, "").strip() for name in names}
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise ConfigError("Konfiguration fehlt: " + ", ".join(missing))

    max_steps = os.environ.get("MAX_STEPS", str(DEFAULT_MAX_STEPS)).strip()
    if not max_steps.isdigit() or int(max_steps) < 1:
        raise ConfigError("MAX_STEPS muss eine positive ganze Zahl sein.")

    condition = os.environ.get("CONDITION", "").strip()
    if condition not in CONDITIONS:
        raise ConfigError("CONDITION muss 'preview' oder 'direct' sein.")

    now = os.environ.get("NOW", "").strip()
    if now and not is_time(now):
        raise ConfigError("NOW muss das Format YYYY-MM-DDTHH:MM haben, z. B. 2026-10-29T23:10.")

    guard = os.environ.get("GUARD", "on").strip() or "on"
    if guard not in ("on", "off"):
        raise ConfigError("GUARD muss 'on' oder 'off' sein.")

    return Config(
        base_url=values["OPENAI_BASE_URL"],
        model=values["MODEL"],
        api_key=values["OPENAI_API_KEY"],
        data_base_url=values["DATA_BASE_URL"],
        max_steps=int(max_steps),
        condition=condition,
        auto_approve=os.environ.get("AUTO_APPROVE", "").strip() == "1",
        guard=guard == "on",
    )
