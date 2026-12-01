import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'agents'))
from presence import Roster, watch


def event(logger, message):
    return f'[23:12:46] [Server thread/INFO] [minecraft/{logger}]: {message}\r\n'.encode()


BOOT = event('DedicatedServer', 'Starting minecraft server version 1.21.1')
READY = event('DedicatedServer', 'Done (9.599s)! For help, type "help"')
JOIN = event('MinecraftServer', 'Player_1 joined the game')
LEAVE = event('MinecraftServer', 'Player_1 left the game')


class PresenceTest(unittest.TestCase):
    def test_watch_sends_count_on_each_change(self):
        class Finished(Exception):
            pass

        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            (data / 'game.json').write_text(json.dumps({'generation': 'one', 'status': 'running'}))
            log = data / 'java-console.log'
            log.write_bytes(BOOT + READY)
            reports = []

            def send(_config, route, payload):
                self.assertEqual(route, 'presence')
                reports.append(payload)
                if len(reports) == 3:
                    raise Finished()
                with log.open('ab') as f:
                    f.write(JOIN if len(reports) == 1 else LEAVE)
                return {'accepted': True}

            with patch('presence.report', side_effect=send), \
                    patch('presence.time.sleep', side_effect=[None, None, AssertionError('missed event')]) as sleep, \
                    self.assertRaises(Finished):
                watch({}, data)
            self.assertEqual(reports, [{'generation': 'one', 'players': n} for n in (0, 1, 0)])
            self.assertEqual([args.args for args in sleep.call_args_list], [(0.25,), (0.25,)])

    def test_events_and_generation(self):
        with tempfile.TemporaryDirectory() as folder:
            data = Path(folder)
            game = data / 'game.json'
            log = data / 'java-console.log'
            game.write_text(json.dumps({'generation': 'one', 'status': 'running'}))
            log.write_bytes(BOOT + READY + JOIN)
            roster = Roster()
            self.assertEqual(roster.sample(data), ('one', 1))
            with log.open('ab') as f:
                f.write(JOIN + event('MinecraftServer', '<Player_1> Another joined the game'))
                f.write(event('PlayerList', 'Another joined the game'))
                f.write(LEAVE[:-2])
            self.assertEqual(roster.sample(data), ('one', 1))
            with log.open('ab') as f:
                f.write(b'\r\n')
            self.assertEqual(roster.sample(data), ('one', 0))
            with log.open('ab') as f:
                f.write(event('MinecraftServer', 'Renamed (formerly known as Old) joined the game'))
            self.assertEqual(roster.sample(data), ('one', 1))
            log.write_bytes(READY + JOIN)
            self.assertIsNone(roster.sample(data))
            newer = data / 'new.log'
            newer.write_bytes(BOOT + READY)
            os.replace(newer, log)
            self.assertEqual(roster.sample(data), ('one', 0))
            game.write_text(json.dumps({'generation': 'two', 'status': 'starting'}))
            self.assertIsNone(roster.sample(data))
            log.write_bytes(BOOT + READY + JOIN)
            game.write_text(json.dumps({'generation': 'two', 'status': 'running'}))
            self.assertEqual(roster.sample(data), ('two', 1))
            with log.open('ab') as f:
                f.write(event('MinecraftServer', 'Stopping server'))
            self.assertIsNone(roster.sample(data))


if __name__ == '__main__':
    unittest.main()
