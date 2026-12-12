"""T16 owner pilot, stage 1 (VMs in GNS3, no uplink). Runs inside each guest.

Receiver VM (192.0.2.10): the hub, plus node 'station' (the PC that receives
requests and approves them locally). Sender VM (192.0.2.11): node 'laptop'.

The tests are the seven in docs/owner-pilot.md. Enrollment files are carried
over a small lab-only TCP 'carrier' on the isolated link, standing in for the
USB stick. The printed safety code of each side rides along, standing in for
reading it aloud; the scripted operator types yes only if the codes match.
Every Arbiter step uses the real CLI.
"""

import asyncio
import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys

LOCAL = os.environ.get('ARBTEST_LOCAL_BASE')  # dry run on one machine over loopback
BASE = pathlib.Path(LOCAL or '/opt/arbiter-pilot')
HUB = BASE / 'hub'
STATION = BASE / 'station'
LAPTOP = BASE / 'laptop'
CARRY = BASE / 'carry'
SHARED = BASE / 'shared'
PRIVATE = BASE / 'private'
NOTES_TEXT = 'T16 pilot test folder line one'
HUB_IP = '127.0.0.1' if LOCAL else '192.0.2.10'
PORT = '8765'
URL = f'wss://{HUB_IP}:{PORT}'
CARRIER_PORT = 9000
CODE = re.compile(r'safety code: ([0-9a-f]{2}(?::[0-9a-f]{2}){9})')
DECLINE = 'denied: local operator declined approval'


def report(message):
    print(f'ARBTEST {message}', flush=True)


def check_isolation(role):
    for family in ('-4', '-6'):
        result = subprocess.check_output(['ip', family, 'route', 'show', 'default'], text=True)
        assert not result.strip(), f'{family} default route found'
    address = HUB_IP if role == 'receiver' else '192.0.2.11'
    interfaces = subprocess.check_output(['ip', '-4', '-brief', 'address'], text=True)
    assert f'{address}/24' in interfaces, interfaces
    report(f'{role} address={address}/24, IPv4 and IPv6 default routes absent')


class Proc:
    """A CLI process whose output is collected so we can wait for text."""

    def __init__(self, name, process):
        self.name, self.p, self.out, self.pos = name, process, '', 0
        self._changed = asyncio.Event()
        self._task = asyncio.create_task(self._read())

    async def _read(self):
        line = ''
        while chunk := await self.p.stdout.read(4096):
            text = chunk.decode(errors='replace')
            self.out += text
            line += text
            *done, line = line.split('\n')
            for item in done:
                if item.strip():
                    report(f'{self.name}: {item.strip()}')
            self._changed.set()
        if line.strip():
            report(f'{self.name}: {line.strip()}')
        self._changed.set()

    async def expect(self, needle, timeout=60):
        async with asyncio.timeout(timeout):
            while (at := self.out.find(needle, self.pos)) < 0:
                if self._task.done():
                    raise RuntimeError(f'{self.name} exited before {needle!r}: {self.out[self.pos:]}')
                self._changed.clear()
                await self._changed.wait()
        seen, self.pos = self.out[self.pos:at + len(needle)], at + len(needle)
        return seen

    async def write(self, text):
        self.p.stdin.write(f'{text}\n'.encode())
        await self.p.stdin.drain()

    async def finish(self, timeout=20):
        await asyncio.wait_for(self.p.wait(), timeout)
        await self._task
        return self.p.returncode

    async def quit(self):
        if self.p.returncode is None:
            try:
                await self.write('/quit')
                await self.finish(8)
            except (TimeoutError, ConnectionError):
                self.p.terminate()
                await self.p.wait()


async def cli(name, data, *args):
    process = await asyncio.create_subprocess_exec(
        sys.executable, '-u', '-m', 'arbiter', '--data', str(data), *map(str, args),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT, cwd=BASE,
    )
    return Proc(name, process)


async def run(name, data, *args):
    proc = await cli(name, data, *args)
    code = await proc.finish(60)
    return code, proc.out


async def guided(name, data, args, expected_code):
    """Run join or approve-join and answer the prompt like a person comparing codes."""
    proc = await cli(name, data, *args)
    shown = await proc.expect('Type yes: ')
    (code,) = CODE.findall(shown)
    match = code == expected_code
    report(f'{name}: shown code {code}, other side said {expected_code}, match={match}')
    await proc.write('yes' if match else 'no')
    assert await proc.finish(60) == 0 and match, proc.out
    return proc.out


def events(path):
    return [json.loads(line)['event'] for line in path.read_text(encoding='utf-8').splitlines()]


def dump(label, path):
    for line in path.read_text(encoding='utf-8').splitlines():
        report(f'{label} {line}')


# ---------- receiver ----------

class Receiver:
    def __init__(self):
        self.hub = None
        self.station = None
        self.hub_code = None
        self.answers = []

    async def start_hub(self):
        self.hub = await cli('hub', HUB, 'hub', '--host', HUB_IP, '--port', PORT)
        await self.hub.expect('Hub on wss://')

    async def stop_hub(self):
        if os.name == 'nt':
            self.hub.p.terminate()
        else:
            self.hub.p.send_signal(signal.SIGINT)
        await self.hub.finish(10)

    async def restart_hub(self):
        await self.stop_hub()
        await self.start_hub()
        report('hub restarted')

    async def start_station(self):
        self.station = await cli(
            'station', STATION, 'chat', 'station', '--to', 'laptop', '--url', URL,
            '--respond-status', '--respond-actions',
            '--scope', BASE / 'scope.yml', '--actions', BASE / 'pilot-actions.yaml',
        )
        await self.station.expect('Connected as station')

    async def handle(self, request):
        kind = request['kind']
        if kind == 'invite':
            return {'invite': (CARRY / 'invite.json').read_text(encoding='utf-8'),
                    'hub_code': self.hub_code}
        if kind == 'join':
            path = CARRY / 'join-laptop.json'
            path.write_text(request['request'], encoding='utf-8')
            await guided('approve-join', HUB, ['approve-join', path, '--role', 'operator'],
                         request['node_code'])
            report('TEST 1 hub side: laptop enrolled after the codes matched')
            await self.restart_hub()
            await self.start_station()
            return {'ok': True}
        if kind == 'expect':  # sender says what the station should see next
            return await self.station_step(request)
        if kind in ('kill', 'unkill'):
            code, out = await run(kind, HUB, kind)
            assert code == 0, out
            return {'ok': True}
        if kind == 'revoke':
            await self.station.quit()
            code, out = await run('remove-node', HUB, 'remove-node', 'laptop')
            assert code == 0, out
            await self.restart_hub()
            return {'ok': True}
        if kind == 'done':
            return {'ok': True, 'done': True}
        raise ValueError(kind)

    async def station_step(self, request):
        step = request['step']
        if step == 'chat':
            await self.station.expect(f'[laptop -> station | chat] {request["text"]}')
            if request['reply']:
                await self.station.write(request['reply'])
            return {'ok': True}
        if step == 'prompt':
            shown = await self.station.expect('Approve? type yes: ', timeout=90)
            prompt = shown[shown.rfind('ACTION REQUEST'):]
            assert f'ACTION REQUEST: {request["action"]}' in prompt, prompt
            for text in prompt.splitlines():
                if text.strip():
                    report(f'prompt: {text.strip()}')
            report(f'LOCAL APPROVAL {request["action"]}: scripted answer {request["answer"]}')
            await self.station.write(request['answer'])
            return {'ok': True}
        raise ValueError(step)

    async def serve(self):
        finished = asyncio.Event()

        async def client(reader, writer):
            while line := await reader.readline():
                request = json.loads(line)
                report(f'carrier request: {request["kind"]} {request.get("step", "")}')
                try:
                    reply = await self.handle(request)
                except Exception as exc:  # noqa: BLE001  report to the sender, then fail this side too
                    reply = {'ok': False, 'error': repr(exc)}
                    report(f'carrier error: {exc!r}')
                writer.write((json.dumps(reply) + '\n').encode())
                await writer.drain()
                if reply.get('done') or not reply.get('ok', True):
                    finished.set()
            writer.close()

        server = await asyncio.start_server(client, HUB_IP, CARRIER_PORT)
        async with server:
            await finished.wait()

    async def main(self):
        from arbiter.log.chain import verify_chain

        for folder in (HUB, STATION, CARRY, SHARED, PRIVATE):
            folder.mkdir(parents=True, exist_ok=True)
        (SHARED / 'notes.txt').write_bytes((NOTES_TEXT + '\n').encode())
        (PRIVATE / 'secret.txt').write_text('outside the test folder\n', encoding='utf-8')

        # Hub setup, as in docs/owner-pilot.md.
        for args in (['hub-key'], ['hub-tls', '--name', HUB_IP],
                     ['invite', '--hub-url', URL, '--out', CARRY / 'invite.json']):
            code, out = await run(args[0], HUB, *args)
            assert code == 0, out
            if args[0] == 'invite':
                (self.hub_code,) = CODE.findall(out)
        report(f'hub safety code {self.hub_code}')

        # The station is the hub machine's own node: join and approve on this VM.
        out = await guided('station join', STATION,
                           ['join', 'station', '--invite', CARRY / 'invite.json'], self.hub_code)
        (node_code,) = CODE.findall(out.split('Join request saved', 1)[1])
        await guided('station approve-join', HUB,
                     ['approve-join', STATION / 'join-station.json', '--role', 'station'], node_code)
        await self.start_hub()
        code, out = await run('station check-connection', STATION,
                              'check-connection', 'station', '--url', URL)
        assert code == 0 and 'OK.' in out, out

        try:
            await self.serve()
        finally:
            if self.station is not None:
                await self.station.quit()
            if self.hub.p.returncode is None:
                await self.stop_hub()

        hub_log = HUB / 'hub.log.jsonl'
        logs = [('HUB', hub_log)] + [
            (f'STATION-{p.name.split("-")[0].upper()}', p)
            for p in sorted(STATION.glob('*.log.jsonl'))
        ]
        for label, path in logs:
            ok, line, reason = verify_chain(path)
            assert ok, (label, line, reason)
            report(f'{label} VERIFY OK {path.name}: {len(path.read_text().splitlines())} lines')
        hub_events = [e.get('event') for e in events(hub_log)]
        for needed in ('register', 'routed', 'refused', 'connection_check'):
            assert needed in hub_events, (needed, hub_events)
        assert 'while frozen' not in self.station.out, 'a message got through the kill switch'
        assert self.station.out.count('[laptop -> station | chat] hello from laptop') == 1
        assert self.station.out.count('[laptop -> station | chat] after unkill') == 1
        report('TEST 2 station side: each laptop message arrived exactly once; nothing arrived while frozen')
        # Audit gap fix (commit 5e24794): every probe is audited and every entry records the answer.
        (status_log,) = STATION.glob('status-probe-*.log.jsonl')
        (actions_log,) = STATION.glob('actions-*.log.jsonl')
        status = [(e['event'], e.get('approval')) for e in events(status_log)]
        assert status == [('action_denied', 'no'), ('action_allowed', 'yes')], status
        acts = [(e['event'], e.get('approval')) for e in events(actions_log)]
        assert acts == [('action_allowed', 'yes'), ('action_denied', 'not asked')], acts
        report(f'AUDIT FIX PASS status_probe {status}; actions {acts}')
        for label, path in logs:
            dump(f'{label}LOG', path)
        report('T16 PILOT RECEIVER PASS')
        await asyncio.sleep(12)


# ---------- sender ----------

class Sender:
    async def ask(self, **request):
        self.writer.write((json.dumps(request) + '\n').encode())
        await self.writer.drain()
        reply = json.loads(await asyncio.wait_for(self.reader.readline(), 180))
        assert reply.get('ok', True), reply
        return reply

    async def connect(self):
        async with asyncio.timeout(240):
            while True:
                try:
                    self.reader, self.writer = await asyncio.open_connection(HUB_IP, CARRIER_PORT)
                    return
                except OSError:
                    await asyncio.sleep(0.5)

    async def result(self, chat):
        await chat.expect('[station -> laptop | result] ', timeout=90)
        return (await chat.expect('\n', timeout=30)).strip()

    async def main(self):
        for folder in (LAPTOP, CARRY):
            folder.mkdir(parents=True, exist_ok=True)
        await self.connect()

        # TEST 1 enrollment
        invite = await self.ask(kind='invite')
        (CARRY / 'invite.json').write_text(invite['invite'], encoding='utf-8')
        out = await guided('laptop join', LAPTOP,
                           ['join', 'laptop', '--invite', CARRY / 'invite.json'], invite['hub_code'])
        (node_code,) = CODE.findall(out.split('Join request saved', 1)[1])
        await self.ask(kind='join', request=(LAPTOP / 'join-laptop.json').read_text(encoding='utf-8'),
                       node_code=node_code)
        code, out = await run('laptop check-connection', LAPTOP, 'check-connection', 'laptop', '--url', URL)
        assert code == 0 and 'OK.' in out, out
        report('TEST 1 PASS enrollment: codes matched on both sides, check-connection OK')

        chat = await cli('laptop', LAPTOP, 'chat', 'laptop', '--to', 'station', '--url', URL,
                         '--session', 'pilot')
        await chat.expect('Connected as laptop')

        # TEST 2 chat both ways
        await chat.write('hello from laptop')
        await self.ask(kind='expect', step='chat', text='hello from laptop', reply='hello from station')
        await chat.expect('[station -> laptop | chat] hello from station')
        report('TEST 2 PASS chat both ways')

        # TEST 3 status probe with local approval: no, then yes
        await chat.write('/status')
        await self.ask(kind='expect', step='prompt', action='status_probe', answer='no')
        assert await self.result(chat) == DECLINE
        await chat.write('/status')
        await self.ask(kind='expect', step='prompt', action='status_probe', answer='yes')
        assert await self.result(chat) == 'ready'
        report('TEST 3 PASS status_probe: declined -> refused, approved -> ready')

        # read_file inside the one test folder, approved
        await chat.write(f'/do read_file {{"path": "{SHARED.as_posix()}/notes.txt"}}')
        await self.ask(kind='expect', step='prompt', action='read_file', answer='yes')
        assert await self.result(chat) == f'ok: {NOTES_TEXT}'
        report('read_file in the test folder approved and returned the file')

        # TEST 4 out-of-scope: outside the test folder, denied with no prompt
        await chat.write(f'/do read_file {{"path": "{PRIVATE.as_posix()}/secret.txt"}}')
        body = await self.result(chat)
        assert body.startswith('denied: path ') and body.endswith('is outside read_roots'), body
        report('TEST 4 PASS out-of-scope read denied without a prompt')

        # TEST 5 kill switch
        await self.ask(kind='kill')
        await chat.write('while frozen')
        await chat.expect('refused by hub: hub frozen (kill switch)')
        await self.ask(kind='unkill')
        await chat.write('after unkill')
        await self.ask(kind='expect', step='chat', text='after unkill', reply=None)
        report('TEST 5 PASS kill switch: refused while frozen, delivered again after unkill')
        await chat.quit()

        # TEST 6 wrong pin
        fake = BASE / 'fake-hub'
        code, out = await run('fake hub-tls', fake, 'hub-tls', '--name', HUB_IP)
        assert code == 0, out
        wrong = BASE / 'laptop-wrong-pin'
        shutil.copytree(LAPTOP, wrong)
        shutil.copy(fake / 'hub-tls.crt', wrong / 'hub-tls.crt')
        code, out = await run('wrong-pin check-connection', wrong,
                              'check-connection', 'laptop', '--url', URL)
        assert code == 1 and 'TLS pin mismatch' in out, out
        report('TEST 6 PASS a node with a different pinned certificate refuses to connect')

        # TEST 7 revoke
        await self.ask(kind='revoke')
        code, out = await run('revoked check-connection', LAPTOP,
                              'check-connection', 'laptop', '--url', URL)
        assert code == 1 and 'node not enrolled or wrong node key' in out, out
        report('TEST 7 PASS remove-node plus hub restart locks the laptop out')

        key = (LAPTOP / 'node-keys' / 'laptop.key').read_text().strip()
        assert key not in (LAPTOP / 'join-laptop.json').read_text()
        report('laptop private key never left the laptop folder (not in the join request)')
        await self.ask(kind='done')
        report('T16 PILOT SENDER PASS')


if __name__ == '__main__':
    role = sys.argv[1]
    if not LOCAL:
        check_isolation(role)
    BASE.mkdir(parents=True, exist_ok=True)
    os.chdir(BASE)
    asyncio.run(Receiver().main() if role == 'receiver' else Sender().main())
