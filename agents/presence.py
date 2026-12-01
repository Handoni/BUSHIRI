"""Follow the managed server's vanilla join/leave events and report counts."""
import os
import re
import time

from common import read_json, report


PREFIX = rb'^\[\d\d:\d\d:\d\d(?:\.\d+)?\] \[Server thread/INFO\] \[minecraft/'
BOOT = re.compile(PREFIX + rb'DedicatedServer\]: Starting minecraft server version \S+$')
READY = re.compile(PREFIX + rb'DedicatedServer\]: Done \([\d.]+s\)! For help, type "help"$')
MEMBER = re.compile(PREFIX + rb'MinecraftServer\]: ([A-Za-z0-9_]{1,16})'
                    rb'(?: \(formerly known as [A-Za-z0-9_]{1,16}\))? (joined|left) the game$')
STOP = re.compile(PREFIX + rb'MinecraftServer\]: Stopping server$')


class Roster:
    def __init__(self):
        self.reset()

    def reset(self, identity=None):
        self.file = identity
        self.offset = 0
        self.boot = False
        self.ready = False
        self.names = set()

    def apply(self, line):
        if BOOT.fullmatch(line):
            self.names.clear()
            self.boot, self.ready = True, False
        elif self.boot and READY.fullmatch(line):
            self.ready = True
        elif STOP.fullmatch(line):
            self.boot, self.ready = False, False
        elif self.ready:
            member = MEMBER.fullmatch(line)
            if member:
                name, action = member.groups()
                if action == b'joined':
                    self.names.add(name.lower())
                else:
                    self.names.discard(name.lower())

    def sample(self, data):
        game = read_json(data / 'game.json', {})
        generation = game.get('generation')
        if not generation or game.get('status') != 'running':
            if self.file:
                self.reset()
            return None
        with (data / 'java-console.log').open('rb') as log:
            info = os.fstat(log.fileno())
            identity = (generation, info.st_dev, info.st_ino)
            if identity != self.file or info.st_size < self.offset:
                self.reset(identity)
            log.seek(self.offset)
            for line in log:
                if not line.endswith(b'\n'):
                    break
                self.offset += len(line)
                self.apply(line.rstrip(b'\r\n'))
        if self.ready:
            return generation, len(self.names)
        return None


def watch(config, data):
    roster = Roster()
    last = None
    refresh_at = retry_at = 0.0
    while True:
        try:
            current = roster.sample(data)
            now = time.monotonic()
            if current is None:
                last = None
            elif now >= retry_at and (current != last or now >= refresh_at):
                generation, count = current
                try:
                    reply = report(config, 'presence', {'generation': generation, 'players': count})
                except (OSError, ValueError):
                    retry_at = now + 2
                else:
                    # A new generation's first host heartbeat may still be in flight.
                    if reply.get('accepted') is False:
                        retry_at = now + 1
                    else:
                        last, refresh_at = current, now + 30
        except (OSError, ValueError):
            # Windows can briefly hold either file while the supervisor replaces it.
            pass
        time.sleep(0.25)
