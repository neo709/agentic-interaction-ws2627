"""Tests für die Werkzeuge – ohne Netzwerk, fetch_json wird ersetzt."""

import unittest
from unittest.mock import patch

from agent import tools

BASE = "http://data.invalid/v1"


class ToolTests(unittest.TestCase):
    def test_calendar_builds_url(self):
        with patch.object(tools, "fetch_json", return_value={"events": []}) as fetch:
            result, ok = tools.run_tool("calendar", {"date": "2026-10-29"}, BASE)
        fetch.assert_called_once_with(BASE, "calendar/2026-10-29.json")
        self.assertEqual((result, ok), ({"events": []}, True))

    def test_weather_and_connections_build_urls(self):
        with patch.object(tools, "fetch_json", side_effect=self.server) as fetch:
            tools.run_tool("weather", {"city": "muenchen", "date": "2026-10-29"}, BASE)
            tools.run_tool("connections", {"from_city": "ulm", "to_city": "muenchen",
                                           "date": "2026-10-29"}, BASE)
        data_paths = [c.args[1] for c in fetch.call_args_list if c.args[1] != "index.json"]
        self.assertEqual(data_paths, ["weather/muenchen/2026-10-29.json",
                                      "transit/ulm/muenchen/2026-10-29.json"])

    def test_unknown_city_returns_known_cities(self):
        args = {"city": "munich", "date": "2026-10-29"}
        with patch.object(tools, "fetch_json", side_effect=self.server) as fetch:
            result, ok = tools.run_tool("weather", args, BASE)
        self.assertTrue(ok)
        self.assertTrue(result["no_data"])
        self.assertIn("muenchen", result["known_cities"])
        fetch.assert_called_once_with(BASE, "index.json")  # Wetter gar nicht erst abgefragt

    @staticmethod
    def server(base_url, path):
        """Simulierter Datenserver mit Städteliste."""
        if path == "index.json":
            return {"cities": {"ulm": "Ulm", "muenchen": "München"}}
        return {}

    def test_missing_data_is_a_result_not_an_error(self):
        with patch.object(tools, "fetch_json", return_value=None):
            result, ok = tools.run_tool("weather", {"city": "berlin", "date": "2026-10-29"}, BASE)
        self.assertTrue(ok)
        self.assertTrue(result["no_data"])

    def test_invalid_inputs_become_error_results(self):
        cases = [
            ("calendar", {"date": "29.10.2026"}),           # falsches Datumsformat
            ("weather", {"city": "../x", "date": "2026-10-29"}),  # unsicheres Stadtkürzel
            ("calendar", {"day": "2026-10-29"}),            # falscher Parametername
            ("calendar", '{"date":'),                       # kaputtes JSON
            ("flights", {"date": "2026-10-29"}),            # unbekanntes Werkzeug
            ("create_event", {"date": "2026-10-29", "start": "18:00",  # Ende vor Beginn
                              "end": "17:00", "title": "Puffer"}),
            ("create_event", {"date": "2026-10-29", "start": "5 Uhr",  # falsche Uhrzeit
                              "end": "18:00", "title": "Puffer"}),
        ]
        with patch.object(tools, "fetch_json") as fetch:
            for name, args in cases:
                with self.subTest(name=name, args=args):
                    result, ok = tools.run_tool(name, args, BASE)
                    self.assertFalse(ok)
                    self.assertIn("error", result)
        fetch.assert_not_called()

    def test_notes_build_urls(self):
        with patch.object(tools, "fetch_json", return_value={"notes": []}) as fetch_json, \
                patch.object(tools, "fetch_text", return_value="# Notiz") as fetch_text:
            tools.run_tool("list_notes", {}, BASE)
            result, ok = tools.run_tool("read_note", {"note_id": "2026-10-22-standup"}, BASE)
        fetch_json.assert_called_once_with(BASE, "notes/index.json")
        fetch_text.assert_called_once_with(BASE, "notes/2026-10-22-standup.md")
        self.assertEqual((result, ok), ({"id": "2026-10-22-standup", "text": "# Notiz"}, True))

    def test_unsafe_note_id_is_an_error(self):
        with patch.object(tools, "fetch_text") as fetch:
            result, ok = tools.run_tool("read_note", {"note_id": "../context"}, BASE)
        self.assertFalse(ok)
        self.assertIn("error", result)
        fetch.assert_not_called()

    def test_notes_are_not_irreversible(self):
        self.assertEqual(tools.IRREVERSIBLE_TOOLS, {"create_event"})


if __name__ == "__main__":
    unittest.main()
