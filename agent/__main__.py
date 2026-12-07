"""Einstiegspunkte:
  python -m agent "Was steht am 29.10.2026 im Kalender?"   – Frage beantworten
  python -m agent --trigger                                  – von selbst handeln (Übung 6)
"""

import argparse
import sys

from .config import ConfigError, load_config
from .log import LOG_DIR, RunLog
from .loop import StepLimitReached, run_agent
from .trigger import ContextError, run_trigger


def fail(log: RunLog, error: Exception | str, **fields) -> int:
    """Letzter Logeintrag bei einem Fehler, Meldung auf stderr, Exitcode 1."""
    log.write("error", ok=False, message=str(error), **fields)
    print(f"Fehler: {error}", file=sys.stderr)
    return 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Fragen zu Kalender, Wetter und Zügen.")
    parser.add_argument("task", nargs="?", help="die Frage in Anführungszeichen")
    parser.add_argument("--trigger", action="store_true",
                        help="ohne Frage: im Kontext nachsehen, ob etwas zu tun ist")
    arguments = parser.parse_args()
    if arguments.trigger and arguments.task:
        parser.error("Entweder eine Frage oder --trigger, nicht beides.")
    if not arguments.trigger and not arguments.task:
        parser.error("Bitte eine Frage oder --trigger angeben.")

    log = RunLog(LOG_DIR)
    log.origin = "trigger" if arguments.trigger else "request"
    try:
        config = load_config()
        log.model = config.model
        log.condition = config.condition
        if arguments.trigger:
            answer = run_trigger(config, log)
        else:
            log.write("user_task", task=arguments.task)
            answer = run_agent(arguments.task, config, log)
    except ConfigError as error:
        return fail(log, error, reason="config")
    except ContextError as error:
        return fail(log, error, reason="context")
    except StepLimitReached as error:
        return fail(log, error, reason="step_limit", step=error.step)
    except KeyboardInterrupt:
        # Strg+C, z. B. während der Rückfrage – auch dann bekommt das Log einen Abschluss.
        return fail(log, "Abgebrochen mit Strg+C.", reason="interrupted")
    except Exception as error:
        # Unerwarteter Fehler: Auch dann soll das Log zeigen, wie der Lauf endete.
        return fail(log, error, reason="unexpected")

    print(answer)
    return 0


if __name__ == "__main__":
    sys.exit(main())
